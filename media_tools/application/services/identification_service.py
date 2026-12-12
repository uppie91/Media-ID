"""Identificatie op titel (+ jaar): van zoekresultaat naar een volledige set provider-ID's.

Volgorde (spec §3.9.3/§3.9.4):
1. zoek bij alle providers;
2. kies één kandidaat bij de primaire provider (TMDb, anders TVDB/OMDb), alleen bij een
   duidelijke titel- en jaarmatch; bij twijfel wordt níets gekozen en krijg je de opties;
3. haal details op bij die provider: dat levert IMDb-ID (en voor series TVDB-ID) op;
4. vraag de andere providers op die ID's, niet opnieuw op titel;
5. pas als er dan nog geen IMDb-ID is: OMDb zoeken met titelvarianten (originele titel,
   zonder accenten, zonder leestekens, zonder lidwoord), steeds met jaarcontrole.

Daarna worden de velden van alle providers samengevoegd volgens de prioriteitsmatrix
(``domain/priorities.py``); afwijkingen staan als ``ConflictRecord`` in ``meta.conflicts``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.domain.merge import MovieMeta, SeriesMeta, merge_movie, merge_series
from media_tools.domain.models import (
    CancelToken,
    Candidate,
    LookupResult,
    LookupStatus,
    MediaKind,
    ProviderIds,
    ProviderName,
)
from media_tools.domain.titles import (
    qualifier_year,
    title_extends,
    title_similarity,
    title_variants,
    titles_match,
)

SPELLING_SIMILARITY = 0.95  # minimale gelijkenis voor een spellingsvariant ('Transsylvania' ~ 'Transylvania')

PRIMARY_ORDER = {
    MediaKind.MOVIE: (ProviderName.TMDB, ProviderName.OMDB),
    MediaKind.SERIES: (ProviderName.TMDB, ProviderName.TVDB, ProviderName.OMDB),
}


@dataclass(frozen=True)
class Choice:
    chosen: Candidate | None
    options: tuple[Candidate, ...] = ()  # bij twijfel: de kandidaten waaruit gekozen moet worden
    reason: str = ""
    ambiguous: bool = False  # meerdere titels die echt overeenkomen: de gebruiker moet kiezen
    weak: bool = False  # gekozen terwijl de titel afwijkt: een andere bron met een gelijke titel gaat voor


def _year(c: Candidate) -> int | None:
    return c.year if c.year is not None else qualifier_year(c.title)


def matches_title(c: Candidate, title: str) -> bool:
    return titles_match(c.title, title) or titles_match(c.original_title, title)


def _related(c: Candidate, title: str) -> bool:
    return title_extends(c.title, title) or title_extends(c.original_title, title)


def list_options(candidates: tuple[Candidate, ...], title: str, limit: int = 40) -> tuple[Candidate, ...]:
    """Kandidaten voor een keuzelijst: gelijke titels én titels die erop voortbouwen
    (vervolgdelen, 'Titel: Ondertitel'). Valt terug op alle resultaten als niets past."""
    picked = tuple(c for c in candidates if matches_title(c, title) or _related(c, title))
    return (picked or candidates)[:limit]


def choose_candidate(candidates: tuple[Candidate, ...], title: str, year: int | None) -> Choice:
    """Kies alleen bij een eenduidige match; anders geen keuze maar opties."""
    candidates = tuple(c if c.year is not None or _year(c) is None else replace(c, year=_year(c)) for c in candidates)
    matching = [c for c in candidates if titles_match(c.title, title) or titles_match(c.original_title, title)]
    if year is not None:
        exact = [c for c in matching if c.year == year]
        if len(exact) == 1:
            return Choice(exact[0], reason="titel en jaar komen overeen")
        if len(exact) > 1:
            return Choice(None, tuple(exact), "meerdere kandidaten met dezelfde titel en hetzelfde jaar", ambiguous=True)
        near = [c for c in matching if c.year is not None and abs(c.year - year) == 1]
        if len(near) == 1:
            return Choice(near[0], reason=f"titel komt overeen, jaar wijkt 1 af ({near[0].year})")
        if len(near) > 1:
            return Choice(None, tuple(near), "meerdere kandidaten binnen 1 jaar", ambiguous=True)
        same_year = [c for c in candidates if c.year == year]
        if len(same_year) == 1 and len(candidates) == 1:
            return Choice(same_year[0], reason="enige resultaat in dat jaar; titel wijkt af", weak=True)
        return Choice(None, list_options(candidates, title), "geen kandidaat met deze titel in dat jaar")
    if len(matching) == 1:
        return Choice(matching[0], reason="titel komt overeen")
    if len(matching) > 1:
        return Choice(None, list_options(candidates, title), "meerdere kandidaten met deze titel; geef een jaar op", ambiguous=True)
    return Choice(None, list_options(candidates, title), "geen kandidaat met deze titel")


def merge_ids(base: ProviderIds, extra: ProviderIds) -> ProviderIds:
    """Vul ontbrekende ID's aan; bestaande ID's worden nooit overschreven."""
    return ProviderIds(
        imdb=base.imdb or extra.imdb,
        tmdb=base.tmdb if base.tmdb is not None else extra.tmdb,
        tvdb=base.tvdb if base.tvdb is not None else extra.tvdb,
        tvmaze=base.tvmaze if base.tvmaze is not None else extra.tvmaze,
    )


def merged_meta(kind: MediaKind, ids: ProviderIds, details: dict[ProviderName, LookupResult]) -> MovieMeta | SeriesMeta | None:
    """Voeg de gevonden details samen; ``None`` als geen enkele provider details leverde."""
    records = {p: r.value for p, r in details.items() if r.ok and r.value is not None}
    if not records:
        return None
    return merge_movie(records, ids) if kind is MediaKind.MOVIE else merge_series(records, ids)


def consistency_warnings(chosen: Candidate, ids: ProviderIds, details: dict[ProviderName, LookupResult]):
    """Signaleer dat providers mogelijk níet dezelfde titel bedoelen (remake, verkeerde ID-koppeling)."""
    for provider, result in details.items():
        if not result.ok:
            continue
        record = result.value
        for name in ("imdb", "tmdb", "tvdb"):
            theirs, ours = getattr(record.ids, name), getattr(ids, name)
            if theirs is not None and ours is not None and theirs != ours:
                yield f"{provider.value} koppelt {name}={theirs}, maar gekozen is {name}={ours}"
        if chosen.year is not None and record.year is not None and abs(record.year - chosen.year) > 1:
            yield f"{provider.value} geeft jaar {record.year}, gekozen titel is van {chosen.year}"


@dataclass(frozen=True)
class Identification:
    kind: MediaKind
    title: str
    year: int | None
    status: LookupStatus
    ids: ProviderIds
    chosen: Candidate | None
    options: tuple[Candidate, ...]
    searches: dict[ProviderName, LookupResult]
    details: dict[ProviderName, LookupResult]
    notes: tuple[str, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)  # mogelijk verkeerde koppeling: controleren
    meta: MovieMeta | SeriesMeta | None = None  # samengevoegde velden met bron per veld en conflicten


class IdentificationService:
    def __init__(self, queries: MetadataQueryService):
        self._q = queries

    def _details(self, kind: MediaKind, ids: ProviderIds, only, cancel):
        return self._q.movie(ids, only, cancel) if kind is MediaKind.MOVIE else self._q.series(ids, only, cancel)

    def resolve(
        self, kind: MediaKind, ids: ProviderIds, cancel: CancelToken | None = None, first: ProviderName | None = None
    ) -> tuple[ProviderIds, dict[ProviderName, LookupResult]]:
        """Haal details op bij alle providers en vul ID's aan.

        Een provider die eerst niets kon (bijv. OMDb zonder IMDb-ID) wordt opnieuw gevraagd zodra
        een andere provider het ontbrekende ID heeft geleverd. Netwerkfouten worden niet herhaald.
        """
        retry_on = {LookupStatus.UNSUPPORTED, LookupStatus.INVALID_INPUT, LookupStatus.NOT_FOUND}
        order = ([first] if first else []) + [p for p in self._q.providers if p is not first]
        details: dict[ProviderName, LookupResult] = {}
        pending = [p for p in order if p in self._q.providers]
        for _ in range(3):
            asked_with = ids
            for provider in list(pending):
                result = self._details(kind, ids, [provider], cancel)[provider]
                details[provider] = result
                if result.ok:
                    ids = merge_ids(ids, result.value.ids)
                if result.ok or result.status not in retry_on:
                    pending.remove(provider)
            if not pending or ids == asked_with:
                break
        return ids, details

    def identify(
        self, kind: MediaKind, title: str, year: int | None = None, cancel: CancelToken | None = None, min_year: int | None = None
    ) -> Identification:
        """``min_year``: zonder jaartal alleen kandidaten vanaf dit jaar overwegen (bijv. voor 3D-films),
        tenzij geen enkele recente kandidaat bij de titel past."""
        notes: list[str] = []
        searches = self._q.search(kind, title, year, cancel=cancel)

        chosen: Candidate | None = None
        options: tuple[Candidate, ...] = ()
        weak: tuple[ProviderName, Choice] | None = None
        for provider in PRIMARY_ORDER[kind]:
            result = searches.get(provider)
            if result is None or result.status not in (LookupStatus.FOUND, LookupStatus.NOT_FOUND):
                continue
            candidates = result.value if result.ok else ()
            if min_year is not None and year is None and candidates:
                recent = tuple(c for c in candidates if _year(c) is None or _year(c) >= min_year)
                if any(matches_title(c, title) or _related(c, title) for c in recent):
                    if len(recent) < len(candidates):
                        notes.append(f"{provider.value}: alleen kandidaten vanaf {min_year} bekeken")
                    candidates = recent
            choice = choose_candidate(candidates, title, year) if candidates else Choice(None)
            if choice.chosen is None and year is not None:
                # Providers filteren soms strikt op jaar; zoek opnieuw zonder jaar en sta 1 jaar verschil toe.
                retry = self._q.search(kind, title, None, [provider], cancel)[provider]
                if retry.ok:
                    second = choose_candidate(retry.value, title, year)
                    if second.chosen or second.options:
                        choice = Choice(second.chosen, second.options, second.reason + " (gezocht zonder jaar)", second.ambiguous, second.weak)
            if choice.chosen is None and not choice.options:
                continue
            if choice.chosen and choice.weak:
                if weak is None:
                    weak = (provider, choice)
                continue
            if choice.chosen:
                chosen = choice.chosen
                notes.append(f"Gekozen bij {provider.value}: {choice.reason}")
                break
            if choice.ambiguous or not options:
                # bij echte twijfel tonen we de kandidaten van déze bron, ook als een
                # eerdere bron al (niet-passende) kandidaten opleverde
                options = choice.options
                notes.append(f"{provider.value}: {choice.reason}")
            if choice.ambiguous:
                # Een hogere bron ziet meerdere titels die echt overeenkomen: niet stilletjes
                # een andere bron laten kiezen, maar de gebruiker laten kiezen.
                break

        if chosen is None and weak is not None and not any(c for c in options if matches_title(c, title)):
            provider, choice = weak
            chosen = choice.chosen
            options = ()
            notes.append(f"Gekozen bij {provider.value}: {choice.reason}")
        return self._complete(kind, title, year, chosen, options, searches, notes, cancel)

    def identify_by_spelling(
        self, kind: MediaKind, title: str, year: int | None = None, cancel: CancelToken | None = None,
        min_year: int | None = None,
    ) -> Identification | None:
        """Laatste redmiddel als ``identify`` niets vond: zoek met telkens één woord minder en accepteer
        alleen een kandidaat die vrijwel gelijk gespeld is ('Hotel Transsylvania' -> 'Hotel Transylvania').
        Alleen als er precies één zo'n kandidaat is (bij een jaartal: in dat jaar, 1 jaar marge)."""
        words = title.split()
        if len(words) < 2 or len(words) > 6:
            return None
        provider = PRIMARY_ORDER[kind][0]
        if provider not in self._q.providers:
            return None
        seen: dict[tuple, Candidate] = {}
        for i in range(len(words)):
            query = " ".join(words[:i] + words[i + 1:])
            result = self._q.search(kind, query, None, [provider], cancel)[provider]
            if not result.ok:
                continue
            for c in result.value:
                key = c.ids.tmdb or c.ids.imdb or c.ids.tvdb or (c.title, c.year)
                seen.setdefault(key, c)
        close = [
            c for c in seen.values()
            if max(title_similarity(c.title, title), title_similarity(c.original_title, title)) >= SPELLING_SIMILARITY
            and (year is None or (_year(c) is not None and abs(_year(c) - year) <= 1))
            and (min_year is None or year is not None or _year(c) is None or _year(c) >= min_year)
        ]
        if len(close) != 1:
            return None
        chosen = close[0]
        notes = [f"Gevonden via spellingsvariant: '{title}' ~ '{chosen.title}' bij {provider.value}"]
        result = self._complete(kind, title, year, chosen, (), {}, notes, cancel, user_choice=True)
        return replace(result, warnings=result.warnings + (f"spelling wijkt af: '{chosen.title}'",))

    def confirm(
        self, kind: MediaKind, candidate: Candidate, title: str, year: int | None = None,
        searches: dict[ProviderName, LookupResult] | None = None, cancel: CancelToken | None = None,
    ) -> Identification:
        """Maak de identificatie af met een door de gebruiker gekozen kandidaat."""
        notes = [f"Gekozen door gebruiker: {candidate.title} ({candidate.year or '?'}) bij {candidate.provider.value}"]
        return self._complete(kind, title, year, candidate, (), searches or {}, notes, cancel, user_choice=True)

    def candidate_ids(self, kind: MediaKind, candidates: tuple[Candidate, ...], cancel: CancelToken | None = None) -> tuple[Candidate, ...]:
        """Vul de ID's van kandidaten aan (één detailopvraging per kandidaat bij de eigen provider),
        zodat de gebruiker ze in een keuzelijst kan controleren."""
        enriched = []
        for c in candidates:
            result = self._details(kind, c.ids, [c.provider], cancel)[c.provider]
            enriched.append(replace(c, ids=merge_ids(c.ids, result.value.ids)) if result.ok else c)
        return tuple(enriched)

    @staticmethod
    def all_options(result: "Identification", limit: int = 40) -> tuple[Candidate, ...]:
        """Kandidaten voor de keuzelijst bij de eerste bruikbare primaire provider."""
        for provider in PRIMARY_ORDER[result.kind]:
            search = result.searches.get(provider)
            if search is not None and search.ok:
                return list_options(search.value, result.title, limit)
        return result.options

    def _complete(self, kind, title, year, chosen, options, searches, notes, cancel, user_choice: bool = False) -> "Identification":
        details: dict[ProviderName, LookupResult] = {}
        ids = ProviderIds()
        if chosen is not None:
            ids, details = self.resolve(kind, chosen.ids, cancel, first=chosen.provider)

        if ids.imdb is None and ProviderName.OMDB in self._q.providers and (chosen is not None or not options):
            extra_titles = (chosen.title, chosen.original_title) if chosen else ()
            fallback = self._omdb_by_variants(kind, title, year, extra_titles, cancel, notes)
            if fallback is not None:
                ids = merge_ids(ids, fallback.ids)
                if chosen is None:
                    chosen = fallback
                details.update(self._details(kind, ids, [ProviderName.OMDB], cancel))

        warnings: list[str] = list(consistency_warnings(chosen, ids, details)) if chosen else []
        if chosen is not None and not user_choice and not (titles_match(chosen.title, title) or titles_match(chosen.original_title, title)):
            warnings.append(f"gekozen titel '{chosen.title}' wijkt af van '{title}'")

        if chosen is None:
            status = LookupStatus.NOT_FOUND
            if options:
                notes.append("Geen automatische keuze: kies een kandidaat.")
        else:
            status = LookupStatus.FOUND
            if ids.imdb is None:
                notes.append("Geen IMDb-ID gevonden.")
        meta = merged_meta(kind, ids, details) if chosen is not None else None
        return Identification(kind, title, year, status, ids, chosen, options if chosen is None else (), searches, details,
                              tuple(notes), tuple(warnings), meta)

    def _omdb_by_variants(self, kind, title, year, extra_titles, cancel, notes) -> Candidate | None:
        for variant in title_variants(title, *extra_titles):
            if variant == title.strip():
                continue  # de gewone titel is al in de eerste zoekronde geprobeerd
            result = self._q.search(kind, variant, year, [ProviderName.OMDB], cancel)[ProviderName.OMDB]
            if not result.ok:
                continue
            choice = choose_candidate(result.value, variant, year)
            if choice.chosen is None:
                # de variant kan de originele titel zijn: vergelijk ook met de gevraagde titel
                choice = choose_candidate(result.value, title, year)
            if choice.chosen:
                notes.append(f"OMDb gevonden via titelvariant '{variant}'")
                return choice.chosen
        return None
