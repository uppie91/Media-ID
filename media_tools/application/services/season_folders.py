"""Seizoensmappen van één serie koppelen aan de seizoenen bij de providers.

Het seizoennummer komt uit de mapnaam ('Season 01', 'Seizoen 1', 'S01', 'Specials' = 0). Per serie
wordt het seizoensoverzicht één keer opgehaald (zelfde bron als ``query serie --seizoenen``); per map
worden daarna alleen de afleveringen geteld. Niets wordt stil opgelost: dubbele seizoennummers,
onbekende seizoenen en afwijkende aantallen krijgen een status.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from media_tools.application.services.episode_files import _today, base_title, coverage
from media_tools.application.services.episode_service import EpisodeService
from media_tools.application.services.folder_identification import (
    ScanStatus,
    empty_remark,
)
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import (
    SPECIALS,
    SeasonOverview,
    SeasonService,
)
from media_tools.domain.episode_names import parse_episode_filename
from media_tools.domain.folder_names import (
    FolderRole,
    ScannedFolder,
    is_extras_folder,
    season_number_from_folder,
)
from media_tools.domain.models import (
    CancelToken,
    LookupStatus,
    ProviderIds,
    ProviderName,
    SeasonOrder,
)
from media_tools.domain.titles import titles_match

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
    series_folder: ScannedFolder | None = None,
) -> list[SeasonFolderResult]:
    """``series_folder``: afleveringen staan direct in de seriemap (geen seizoensmappen). Heeft de
    serie bij de provider precies één regulier seizoen (miniserie), dan geldt de map als dat seizoen."""
    seasons = SeasonService(queries)
    overview = seasons.overview(series_ids, order, cancel)
    base = _base(overview)
    rows = {r.number: r for r in overview.rows}
    numbers = {f.path: season_number_from_folder(f.name) for f in folders}
    single_note = ""
    if series_folder is not None:
        regular = [n for n, r in rows.items() if n != SPECIALS and base is not None and r.by_provider.get(base)]
        if len(regular) != 1:
            return [SeasonFolderResult(series_folder, None, ScanStatus.CHECK, videos=series_folder.videos,
                                       remark="afleveringen staan direct in de seriemap, geen seizoensmappen"
                                       + (f" ({len(regular)} seizoenen bij {base.value})" if base else ""))]
        folders = (series_folder,)
        numbers = {series_folder.path: regular[0]}
        single_note = f"geen seizoensmap; als seizoen {regular[0]} behandeld (enige seizoen bij {base.value})"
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
        result = _matched(queries, seasons, overview, base, row, f, n, order, cancel)
        if single_note:
            result = SeasonFolderResult(result.folder, result.number, result.status, result.ids, result.year, result.videos,
                                        result.episodes, "; ".join(x for x in (single_note, result.remark) if x))
        results.append(result)

    have = {n for n in numbers.values() if n is not None}
    if base is not None:
        for number, row in sorted(rows.items()):
            if number == SPECIALS or number in have or not row.by_provider.get(base):
                continue  # specials zonder map zijn normaal en worden niet gemeld
            ids = _ids(row)
            first = _first_aired(queries, overview.series_ids, base, row, number, order, cancel)
            if first is None or first > _today():
                when = f"eerste uitzending {first}" if first else f"nog geen uitgezonden afleveringen bij {base.value}"
                results.append(SeasonFolderResult(None, number, ScanStatus.NOT_AIRED, ids, _year(row), remark=when))
            else:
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


def _first_aired(queries, series_ids, base, row, number, order, cancel) -> str | None:
    """Eerste uitzenddatum van een seizoen (JJJJ-MM-DD), of ``None`` als geen aflevering een datum heeft."""
    year = _year(row)
    if year is not None and year > int(_today()[:4]):
        return f"{year}"
    result = queries.episodes(series_ids, number, order, [base], cancel).get(base)
    if result is None or not result.ok:
        return _today() if year is not None else None  # onbekend: met een jaartal als uitgezonden behandelen
    dates = sorted(e.aired[:10] for e in result.value if e.aired)
    if dates:
        return dates[0]
    return _today() if year is not None else None  # geen datums: met een jaartal (uit het verleden) als uitgezonden


def _other_order(queries, series_ids, expected_id: int, order, cancel) -> str | None:
    """Waar hoort een TVDB-seizoen-ID uit de mapnaam wel bij? Zoekt in de andere volgordes."""
    for other in SeasonOrder:
        result = queries.seasons(series_ids, other, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
        if result is None or not result.ok:
            continue
        for rec in result.value:
            if rec.provider_season_id == expected_id:
                where = f"seizoen {rec.number}" + (f" in volgorde '{other.value}'" if other is not order else "")
                return where
    return None


def _specials_here(queries, series_ids, names: tuple[str, ...], order, cancel) -> tuple[list[str], bool]:
    """'SxxE00'-bestanden in een gewone seizoensmap koppelen aan seizoen 0 (op titel of datum)."""
    result = queries.episodes(series_ids, SPECIALS, order, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
    specials = result.value if result is not None and result.ok else ()
    notes, all_found = [], True
    for name in names:
        parsed = parse_episode_filename(name)
        hit = next((e for e in specials if parsed.aired and e.aired and e.aired[:10] == parsed.aired), None)
        if hit is None and parsed.title:
            hits = [e for e in specials if e.title and (titles_match(e.title, parsed.title) or base_title(e.title) == base_title(parsed.title))]
            hit = hits[0] if len(hits) == 1 else None
        if hit is not None:
            notes.append(f"special in map: '{parsed.title or name}' = S00E{hit.number:02d}")
        else:
            all_found = False
            notes.append(f"special in map: '{parsed.title or name}' niet gevonden in seizoen 0")
    return notes, all_found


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
    titles: dict[int, str] = {}
    aired: dict[int, str] = {}
    known_extra: tuple[int, ...] = ()
    if number == SPECIALS:
        found = EpisodeService(queries).episodes(seasons.season(overview.series_ids, SPECIALS, order, cancel), cancel)
        if found.status is LookupStatus.FOUND or found.extras:
            lines, extras = found.lines, found.extras
            if extras and not lines:
                # het filter laat niets over (bijv. tekenfilmspecials korter dan 40 minuten): alles telt
                lines, extras = extras, ()
                remarks.append("specials-filter niet toegepast (geen enkele echte special over)")
            numbers = tuple(ln.number for ln in lines)
            known_extra = tuple(ln.number for ln in extras)
            titles = {ln.number: ln.title for ln in (*lines, *extras) if ln.title}
            aired = {ln.number: ln.aired for ln in (*lines, *extras) if ln.aired}
            episodes = len(numbers)
            if extras:
                remarks.append(f"{len(extras)} extra's bij de provider niet meegeteld")
    elif base is ProviderName.TVDB and len(row.by_provider[base]) == 1:
        result = queries.episodes(overview.series_ids, number, order, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
        if result is not None and result.ok:
            numbers = tuple(e.number for e in result.value)
            titles = {e.number: e.title for e in result.value if e.title}
            aired = {e.number: e.aired for e in result.value if e.aired}
            episodes = len(result.value)
    if episodes is None:
        recs = row.by_provider.get(base) or ()
        episodes = recs[0].episode_count if len(recs) == 1 else None

    expected_id = folder.parsed.tvdb_season if folder.parsed else None
    if expected_id is not None and status is not ScanStatus.ERROR:
        found = ids.get(ProviderName.TVDB)
        if found is not None and found != expected_id:
            status = ScanStatus.MISMATCH
            elsewhere = _other_order(queries, overview.series_ids, expected_id, order, cancel)
            remarks.insert(0, f"tvdbs in mapnaam {expected_id}, gevonden {found}"
                           + (f" ({expected_id} is {elsewhere})" if elsewhere else " (onbekend bij tvdb)"))
        elif found == expected_id:
            remarks.insert(0, "tvdbs in mapnaam klopt")
    if folder.role is FolderRole.EMPTY:
        if status is ScanStatus.OK:
            status = ScanStatus.EMPTY
        remarks.append(empty_remark(folder))
    elif folder.video_names and numbers is not None:
        cov = coverage(folder.video_names, number, numbers, titles, aired, known_extra)
        if not cov.complete and status is ScanStatus.OK:
            status = ScanStatus.CHECK
        if cov.summary():
            remarks.append(cov.summary())
        if cov.specials_here:
            notes, all_found = _specials_here(queries, overview.series_ids, cov.specials_here, order, cancel)
            remarks.extend(notes)
            if not all_found and status is ScanStatus.OK:
                status = ScanStatus.CHECK
    elif episodes is not None and folder.videos != episodes and status is ScanStatus.OK:
        status = ScanStatus.CHECK
        more = "meer" if folder.videos > episodes else "minder"
        remarks.append(f"{folder.videos} video's, {episodes} afleveringen bij {base.value} ({more} bestanden; dubbele afleveringen of ontbrekend?)")
    if base is not ProviderName.TVDB:
        remarks.append(f"TVDB niet beschikbaar, seizoenen van {base.value}")
    return SeasonFolderResult(folder, number, status, ids, _year(row), folder.videos, episodes, "; ".join(remarks))
