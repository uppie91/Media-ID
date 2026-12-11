"""Afleveringen van één seizoen, samengevoegd per afleveringsnummer over alle providers.

- De serie-ID's komen uit de identificatie, het seizoen uit ``SeasonService``; er wordt hier
  niets opnieuw gekozen.
- Titel in de originele taal van de serie: TVDB levert de titel in de originele taal, TMDb
  wordt in de originele taal van de serie gevraagd. Volgorde: TVDB, TMDb, TVMaze, OMDb
  (TVMaze en OMDb zijn meestal Engelstalig en dienen alleen als terugval).
- Per aflevering de ID's van elke provider: TVDB-, TMDb- en TVMaze-afleverings-ID en het
  IMDb-ID van de aflevering (via OMDb of een andere provider die het meegeeft).
- Afwijkingen (aflevering ontbreekt bij een provider, uitzenddatum meer dan een dag anders)
  worden gemeld, niet weggepoetst. Verschillende titels worden niet gemeld: die verschillen
  vaak alleen door de taal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import NO_SPECIALS, SPECIALS, SeasonIdentification
from media_tools.domain.models import CancelToken, EpisodeRecord, LookupResult, LookupStatus, ProviderName

TITLE_ORDER = (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE, ProviderName.OMDB)
YEAR_ORDER = (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE)


@dataclass(frozen=True)
class EpisodeLine:
    number: int
    title: str | None
    title_source: ProviderName | None
    aired: str | None
    ids: dict[str, int | str]  # 'tvdb', 'tmdb', 'tvmaze' -> afleverings-ID; 'imdb' -> tt-ID
    by_provider: dict[ProviderName, EpisodeRecord | None]
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class SeasonEpisodes:
    season: SeasonIdentification
    status: LookupStatus
    year: int | None
    language: str | None
    lines: tuple[EpisodeLine, ...]
    results: dict[ProviderName, LookupResult]
    notes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _days_apart(a: str, b: str) -> int | None:
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return None


def _line(number: int, per: dict[ProviderName, EpisodeRecord | None], expected: list[ProviderName]) -> EpisodeLine:
    present = {p: e for p, e in per.items() if e is not None}
    title, source = None, None
    for p in TITLE_ORDER:
        e = present.get(p)
        if e is not None and e.title:
            title, source = e.title, p
            break
    aired = next((present[p].aired for p in TITLE_ORDER if p in present and present[p].aired), None)
    ids: dict[str, int | str] = {}
    for p in (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE):
        e = present.get(p)
        if e is not None and e.provider_episode_id is not None:
            ids[p.value] = e.provider_episode_id
    imdb = next((present[p].imdb for p in (ProviderName.OMDB, *TITLE_ORDER) if p in present and present[p].imdb), None)
    if imdb:
        ids["imdb"] = imdb
    issues = []
    missing = [p.value for p in expected if per.get(p) is None]
    if missing:
        issues.append("ontbreekt bij " + ", ".join(missing))
    dates = [e.aired for e in present.values() if e.aired]
    if any((_days_apart(dates[0], d) or 0) > 1 for d in dates[1:]):
        issues.append("uitzenddatum verschilt: " + ", ".join(f"{p.value} {e.aired}" for p, e in present.items() if e.aired))
    return EpisodeLine(number, title, source, aired, ids, per, tuple(issues))


class EpisodeService:
    def __init__(self, queries: MetadataQueryService):
        self._q = queries

    def episodes(self, season: SeasonIdentification, cancel: CancelToken | None = None) -> SeasonEpisodes:
        """Afleveringen van ``season`` bij alle providers, per nummer naast elkaar."""
        number, order, ids = season.number, season.order, season.series_ids
        raw = self._q.episodes(ids, number, order, None, cancel)
        notes: list[str] = []
        results: dict[ProviderName, LookupResult] = {}
        for provider, result in raw.items():
            if result.status is LookupStatus.UNSUPPORTED:
                if number == SPECIALS and provider in NO_SPECIALS:
                    notes.append(NO_SPECIALS[provider])
                continue  # bijv. dvd-volgorde bij TMDb: telt niet mee
            results[provider] = result
        usable = {p: {e.number: e for e in r.value} for p, r in results.items() if r.ok}
        expected = [p for p in usable if not (number == SPECIALS and p in NO_SPECIALS)]
        numbers = sorted({n for eps in usable.values() for n in eps})
        lines = tuple(_line(n, {p: eps.get(n) for p, eps in usable.items()}, expected) for n in numbers)

        year = next((season.records[p].year for p in YEAR_ORDER if p in season.records and season.records[p].year), None)
        if year is None:
            first = min((ln.aired for ln in lines if ln.aired), default=None)
            year = int(first[:4]) if first and first[:4].isdigit() else None
        language = next((e.language for eps in usable.values() for e in eps.values() if e.language), None)

        warnings = []
        counts = {p: len(eps) for p, eps in usable.items()}
        if len(set(counts[p] for p in expected)) > 1:
            ordered = [p for p in TITLE_ORDER if p in expected]
            warnings.append("aantal afleveringen verschilt: " + ", ".join(f"{p.value} {counts[p]}" for p in ordered))
        problems = sum(1 for ln in lines if ln.issues)
        if problems:
            warnings.append(f"{problems} van de {len(lines)} afleveringen met verschillen (zie '!')")
        if lines and not any(ln.title_source in (ProviderName.TVDB, ProviderName.TMDB) for ln in lines):
            notes.append("Geen titels van TVDB of TMDb; de getoonde titels zijn mogelijk niet in de originele taal")

        status = LookupStatus.FOUND if lines else _failure(results)
        return SeasonEpisodes(season, status, year, language, lines, results, tuple(notes), tuple(warnings))


def _failure(results: dict[ProviderName, LookupResult]) -> LookupStatus:
    for status in (LookupStatus.AUTH_FAILED, LookupStatus.RATE_LIMITED, LookupStatus.UNAVAILABLE, LookupStatus.NOT_CONFIGURED):
        if any(r.status is status for r in results.values()):
            return status
    return LookupStatus.NOT_FOUND
