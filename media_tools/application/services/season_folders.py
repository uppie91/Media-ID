"""Seizoensmappen van één serie koppelen aan de seizoenen bij de providers.

Het seizoennummer komt uit de mapnaam ('Season 01', 'Seizoen 1', 'S01', 'Specials' = 0). Per serie
wordt het seizoensoverzicht één keer opgehaald (zelfde bron als ``query serie --seizoenen``); per map
worden daarna alleen de afleveringen geteld. Niets wordt stil opgelost: dubbele seizoennummers,
onbekende seizoenen en afwijkende aantallen krijgen een status.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from media_tools.application.services.episode_files import coverage
from media_tools.application.services.episode_service import EpisodeService
from media_tools.application.services.folder_identification import ScanStatus, empty_remark
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import SPECIALS, SeasonOverview, SeasonService
from media_tools.domain.folder_names import FolderRole, ScannedFolder, is_extras_folder, season_number_from_folder
from media_tools.domain.models import CancelToken, LookupStatus, ProviderIds, ProviderName, SeasonOrder

ID_PROVIDERS = (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE)
BASE_ORDER = (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE)


@dataclass(frozen=True)
class SeasonFolderResult:
    folder: ScannedFolder | None  # None: seizoen bestaat bij de provider maar heeft geen map
    number: int | None
    status: ScanStatus
    ids: dict[ProviderName, int] = field(default_factory=dict)
    year: int | None = None
    videos: int | None = None
    episodes: int | None = None  # bij seizoen 0: alleen de echte specials
    remark: str = ""


def _base(overview: SeasonOverview) -> ProviderName | None:
    return next((p for p in BASE_ORDER if p in overview.results and overview.results[p].ok), None)


def match_season_folders(
    queries: MetadataQueryService,
    series_ids: ProviderIds,
    folders: tuple[ScannedFolder, ...],
    order: SeasonOrder = SeasonOrder.OFFICIAL,
    cancel: CancelToken | None = None,
) -> list[SeasonFolderResult]:
    seasons = SeasonService(queries)
    overview = seasons.overview(series_ids, order, cancel)
    base = _base(overview)
    rows = {r.number: r for r in overview.rows}
    numbers = {f.path: season_number_from_folder(f.name) for f in folders}
    counts: dict[int, int] = {}
    for n in numbers.values():
        if n is not None:
            counts[n] = counts.get(n, 0) + 1

    results: list[SeasonFolderResult] = []
    for f in folders:
        n = numbers[f.path]
        if n is None:
            if is_extras_folder(f.name):
                results.append(SeasonFolderResult(f, None, ScanStatus.SKIPPED, videos=f.videos, remark="extra's, geen seizoen"))
            else:
                results.append(SeasonFolderResult(f, None, ScanStatus.CHECK, videos=f.videos, remark="geen seizoennummer in mapnaam"))
            continue
        if counts[n] > 1:
            results.append(SeasonFolderResult(f, n, ScanStatus.ERROR, videos=f.videos,
                                              remark=f"seizoen {n} komt in {counts[n]} mappen voor; kies zelf"))
            continue
        if base is None:
            failed = sorted({r.status.value for r in overview.results.values()}) or ["geen providers"]
            results.append(SeasonFolderResult(f, n, ScanStatus.ERROR, videos=f.videos, remark="seizoenen: " + ", ".join(failed)))
            continue
        row = rows.get(n)
        if row is None or not row.by_provider.get(base):
            known = ", ".join(str(k) for k in sorted(rows)) or "geen"
            results.append(SeasonFolderResult(f, n, ScanStatus.NOT_FOUND, videos=f.videos,
                                              remark=f"{base.value} kent seizoen {n} niet (wel: {known})"))
            continue
        results.append(_matched(queries, seasons, overview, base, row, f, n, order, cancel))

    have = {n for n in numbers.values() if n is not None}
    if base is not None:
        for number, row in sorted(rows.items()):
            if number == SPECIALS or number in have or not row.by_provider.get(base):
                continue  # specials zonder map zijn normaal en worden niet gemeld
            ids = _ids(row)
            results.append(SeasonFolderResult(None, number, ScanStatus.MISSING, ids, _year(row), remark="geen map voor dit seizoen"))
    return sorted(results, key=lambda r: (r.number is None, r.number if r.number is not None else 0, r.folder.name if r.folder else ""))


def _ids(row) -> dict[ProviderName, int]:
    ids = {}
    for p in ID_PROVIDERS:
        recs = row.by_provider.get(p) or ()
        if len(recs) == 1 and recs[0].provider_season_id is not None:
            ids[p] = recs[0].provider_season_id
    return ids


def _year(row) -> int | None:
    return next((recs[0].year for p in BASE_ORDER if (recs := row.by_provider.get(p)) and recs[0].year), None)


def _matched(queries, seasons: SeasonService, overview, base, row, folder, number, order, cancel) -> SeasonFolderResult:
    remarks: list[str] = []
    status = ScanStatus.OK
    duplicates = [p.value for p in ID_PROVIDERS if len(row.by_provider.get(p) or ()) > 1]
    if duplicates:
        status = ScanStatus.ERROR
        remarks.append(f"seizoen {number} komt meer dan eens voor bij {', '.join(duplicates)}; geen ID gekozen")
    ids = _ids(row)

    episodes: int | None = None
    numbers: tuple[int, ...] | None = None  # afleveringsnummers bij de provider
    if number == SPECIALS:
        found = EpisodeService(queries).episodes(seasons.season(overview.series_ids, SPECIALS, order, cancel), cancel)
        if found.status is LookupStatus.FOUND or found.extras:
            numbers = tuple(ln.number for ln in found.lines)
            episodes = len(numbers)
            if found.extras:
                remarks.append(f"{len(found.extras)} extra's bij de provider niet meegeteld")
    elif base is ProviderName.TVDB and len(row.by_provider[base]) == 1:
        result = queries.episodes(overview.series_ids, number, order, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
        if result is not None and result.ok:
            numbers = tuple(e.number for e in result.value)
            episodes = len(result.value)
    if episodes is None:
        recs = row.by_provider.get(base) or ()
        episodes = recs[0].episode_count if len(recs) == 1 else None

    expected_id = folder.parsed.tvdb_season if folder.parsed else None
    if expected_id is not None and status is not ScanStatus.ERROR:
        found = ids.get(ProviderName.TVDB)
        if found is not None and found != expected_id:
            status = ScanStatus.MISMATCH
            remarks.insert(0, f"tvdbs in mapnaam {expected_id}, gevonden {found}")
        elif found == expected_id:
            remarks.insert(0, "tvdbs in mapnaam klopt")
    if folder.role is FolderRole.EMPTY:
        if status is ScanStatus.OK:
            status = ScanStatus.EMPTY
        remarks.append(empty_remark(folder))
    elif folder.video_names and numbers is not None:
        cov = coverage(folder.video_names, number, numbers)
        if not cov.complete and status is ScanStatus.OK:
            status = ScanStatus.CHECK
        if cov.summary():
            remarks.append(cov.summary())
    elif episodes is not None and folder.videos != episodes and status is ScanStatus.OK:
        status = ScanStatus.CHECK
        more = "meer" if folder.videos > episodes else "minder"
        remarks.append(f"{folder.videos} video's, {episodes} afleveringen bij {base.value} ({more} bestanden; dubbele afleveringen of ontbrekend?)")
    if base is not ProviderName.TVDB:
        remarks.append(f"TVDB niet beschikbaar, seizoenen van {base.value}")
    return SeasonFolderResult(folder, number, status, ids, _year(row), folder.videos, episodes, "; ".join(remarks))
