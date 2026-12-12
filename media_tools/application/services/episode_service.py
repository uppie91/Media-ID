"""Afleveringen van één seizoen, samengevoegd per afleveringsnummer over alle providers.

- De serie-ID's komen uit de identificatie, het seizoen uit ``SeasonService``; er wordt hier
  niets opnieuw gekozen.
- Titel in de originele taal van de serie: TVDB levert de titel in de originele taal, TMDb
  wordt in de originele taal van de serie gevraagd. Volgorde: TVDB, TMDb, TVMaze, OMDb
  (TVMaze en OMDb zijn meestal Engelstalig en dienen alleen als terugval).
- Per aflevering de ID's van elke provider: TVDB-, TMDb- en TVMaze-afleverings-ID en het
  IMDb-ID van de aflevering (via OMDb of een andere provider die het meegeeft).
- Per aflevering worden de velden samengevoegd volgens de prioriteitsmatrix
  (``domain/priorities.py``) tot een ``EpisodeMeta``; afwijkingen staan als ``ConflictRecord``
  in ``meta.conflicts`` en als regel in ``issues``.
- Afwijkingen (aflevering ontbreekt bij een provider, uitzenddatum meer dan een dag anders,
  ander IMDb-ID) worden gemeld, niet weggepoetst. Titels worden alleen tussen TVDB en TMDb
  vergeleken (beide in de originele taal); TVMaze en OMDb verschillen vaak alleen door de taal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import (
    NO_SPECIALS,
    SPECIALS,
    SeasonIdentification,
)
from media_tools.application.services.specials import (
    SpecialVerdict,
    assign,
    classify,
    load_overrides,
)
from media_tools.domain.merge import EpisodeMeta, merge_episode
from media_tools.domain.models import (
    CancelToken,
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    ProviderName,
)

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
    note: str | None = None  # bij seizoen 0: waarom wel/geen echte special
    meta: EpisodeMeta | None = None  # samengevoegde velden met bron per veld en conflicten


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
    extras: tuple[EpisodeLine, ...] = ()  # seizoen 0: weggefilterde extra's (making-ofs, minisodes, ...)


def _days_apart(a: str, b: str) -> int | None:
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return None


def _ids_of(meta: EpisodeMeta) -> dict[str, int | str]:
    ids: dict[str, int | str] = {}
    for p in (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE):
        if p in meta.episode_ids:
            ids[p.value] = meta.episode_ids[p]
    if meta.imdb:
        ids["imdb"] = meta.imdb
    return ids


def _line(season: int, number: int, per: dict[ProviderName, EpisodeRecord | None], expected: list[ProviderName]) -> EpisodeLine:
    meta = merge_episode(season, number, per)
    issues = []
    missing = [p.value for p in expected if per.get(p) is None]
    if missing:
        issues.append("ontbreekt bij " + ", ".join(missing))
    issues.extend(_conflict_issue(c) for c in meta.conflicts)
    return EpisodeLine(number, meta.title, meta.sources.get("title"), meta.aired, _ids_of(meta), per, tuple(issues), meta=meta)


_FIELD_LABEL = {"title": "titel", "aired": "uitzenddatum", "runtime_minutes": "looptijd", "imdb": "imdb-id"}


def _conflict_issue(conflict) -> str:
    label = _FIELD_LABEL.get(conflict.field, conflict.field)
    values = ", ".join(f"{p.value} {v}" for p, v in conflict.values.items())
    return f"{label} verschilt: {values}" + (" (klein)" if conflict.severity.value == "klein" else "")


class EpisodeService:
    def __init__(self, queries: MetadataQueryService):
        self._q = queries

    def episodes(self, season: SeasonIdentification, cancel: CancelToken | None = None) -> SeasonEpisodes:
        """Afleveringen van ``season`` bij alle providers, per nummer naast elkaar."""
        number, order, ids = season.number, season.order, season.series_ids
        raw = self._q.episodes(ids, number, order, None, cancel)
        tvdb = raw.get(ProviderName.TVDB)
        if number == SPECIALS and tvdb is not None and tvdb.ok:
            return self._specials(season, raw, cancel)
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
        lines = tuple(_line(number, n, {p: eps.get(n) for p, eps in usable.items()}, expected) for n in numbers)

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


def _special_line(v) -> EpisodeLine:
    e, tm, mz = v.episode, v.tmdb, v.tvmaze
    per = {ProviderName.TVDB: e, ProviderName.TMDB: tm, ProviderName.TVMAZE: mz}
    # TVDB is de basis voor specials: nummering, datum en ID's van TVDB
    meta = merge_episode(0, e.number, per)
    issues = tuple(_conflict_issue(c) for c in meta.conflicts if c.field != "aired")
    return EpisodeLine(e.number, meta.title, meta.sources.get("title"), e.aired, _ids_of(meta), per, issues, v.reason, meta)


def _specials_method(self, season: SeasonIdentification, raw, cancel) -> SeasonEpisodes:
    """Seizoen 0: TVDB is de basis (nummering en ID's); TMDb en TVMaze worden op datum/titel
    gekoppeld, want hun nummering van specials wijkt af. Extra's worden apart gehouden."""
    ids = season.series_ids
    tvdb_eps = raw[ProviderName.TVDB].value
    tmdb = raw.get(ProviderName.TMDB)
    tmdb_eps = tmdb.value if tmdb is not None and tmdb.ok else ()
    results: dict[ProviderName, LookupResult] = {ProviderName.TVDB: raw[ProviderName.TVDB]}
    if tmdb is not None and tmdb.status is not LookupStatus.UNSUPPORTED:
        results[ProviderName.TMDB] = tmdb
    provider_of = getattr(self._q, "provider", None)
    maze_provider = provider_of(ProviderName.TVMAZE) if provider_of else None
    maze = maze_provider.get_specials(ids, cancel=cancel) if maze_provider is not None and hasattr(maze_provider, "get_specials") else None
    if maze is not None:
        results[ProviderName.TVMAZE] = maze
    notes: list[str] = []
    warnings: list[str] = []
    if maze is not None and maze.ok:
        verdicts = classify(tvdb_eps, maze.value, tmdb_eps, load_overrides().get(str(ids.tvdb), {}))
    else:
        tm = assign(tvdb_eps, tmdb_eps)
        verdicts = [SpecialVerdict(e, True, "niet gefilterd", None, tm.get(e.number)) for e in sorted(tvdb_eps, key=lambda e: e.number)]
        warnings.append("TVMaze niet beschikbaar: echte specials en extra's (making-ofs, minisodes) zijn niet gescheiden")
    lines = tuple(_special_line(v) for v in verdicts if v.is_special)
    extras = tuple(_special_line(v) for v in verdicts if not v.is_special)
    if extras:
        notes.append(f"{len(lines)} echte specials; {len(extras)} extra's (making-ofs, minisodes, prequels, documentaires) "
                     "weggelaten, tonen met --extras")
    for v in verdicts:
        if v.reason.startswith("handmatig"):
            notes.append(f"S00E{v.episode.number:02d} {v.episode.title}: {v.reason}")
    year = next((season.records[p].year for p in YEAR_ORDER if p in season.records and season.records[p].year), None)
    language = next((e.language for e in tmdb_eps if e.language), None)
    status = LookupStatus.FOUND if lines else LookupStatus.NOT_FOUND
    return SeasonEpisodes(season, status, year, language, lines, results, tuple(notes), tuple(warnings), extras)


EpisodeService._specials = _specials_method


def _failure(results: dict[ProviderName, LookupResult]) -> LookupStatus:
    for status in (LookupStatus.AUTH_FAILED, LookupStatus.RATE_LIMITED, LookupStatus.UNAVAILABLE, LookupStatus.NOT_CONFIGURED):
        if any(r.status is status for r in results.values()):
            return status
    return LookupStatus.NOT_FOUND
