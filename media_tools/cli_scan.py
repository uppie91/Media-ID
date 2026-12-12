"""``media-id scan films|3d|series``: mediamappen doorlopen (alleen-lezen) en per film/serie de ID's zoeken."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from typing import TextIO

from media_tools.application.services.folder_identification import (
    FolderResult,
    RangeCheck,
    ScanStatus,
    ScanUnit,
    check_ranges,
    identify_folder,
    scan_units,
)
from media_tools.application.services.identification_service import IdentificationService
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_folders import SeasonFolderResult, match_season_folders
from media_tools.domain.folder_names import FolderRole, ScannedFolder
from media_tools.domain.models import MediaKind, ProviderName, SeasonOrder
from media_tools.infrastructure.filesystem.folder_scanner import scan_media

HEADERS = ("Map", "Gevonden titel", "Jaar", "IMDb", "TMDb", "TVDB", "Status", "Opmerking")
SEASON_HEADERS = ("Serie", "Seizoensmap", "Seiz", "TVDB", "TMDb", "TVMaze", "Jaar", "Video's", "Afl.", "Status", "Opmerking")
NOUN = {"films": "Films", "3d": "3D-films", "series": "Series"}


def _row(r: FolderResult) -> tuple[str, ...]:
    return (
        r.folder.relative or r.folder.path,
        r.title or "",
        str(r.year) if r.year else "",
        r.ids.imdb or "",
        str(r.ids.tmdb) if r.ids.tmdb else "",
        str(r.ids.tvdb) if r.ids.tvdb else "",
        r.status.value,
        r.remark,
    )


def _print_table(headers, rows: list[tuple[str, ...]], out: TextIO) -> None:
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers[:-1])]

    def fmt(cells):
        return "  ".join(c.ljust(w) for c, w in zip(cells, widths)) + "  " + cells[-1]

    print(fmt(headers).rstrip(), file=out)
    print("  ".join("-" * w for w in widths) + "  " + "-" * len(headers[-1]), file=out)
    for row in rows:
        print(fmt(row).rstrip(), file=out)


def _season_row(series: FolderResult, r: SeasonFolderResult) -> tuple[str, ...]:
    def num(v):
        return "" if v is None else str(v)
    return (
        series.folder.relative,
        r.folder.name if r.folder else "-",
        num(r.number),
        num(r.ids.get(ProviderName.TVDB)),
        num(r.ids.get(ProviderName.TMDB)),
        num(r.ids.get(ProviderName.TVMAZE)),
        num(r.year),
        num(r.videos),
        num(r.episodes),
        r.status.value,
        r.remark,
    )


def _seasons_for(service, series: FolderResult, unit: ScanUnit, order: SeasonOrder) -> list[SeasonFolderResult]:
    if not unit.seasons:
        if unit.folder.role is FolderRole.MEDIA and unit.identify:
            if not any((series.ids.tvdb, series.ids.tmdb, series.ids.tvmaze, series.ids.imdb)):
                return [SeasonFolderResult(unit.folder, None, ScanStatus.CHECK, videos=unit.folder.videos,
                                           remark="afleveringen staan direct in de seriemap, geen seizoensmappen")]
            return match_season_folders(service, series.ids, (), order, series_folder=unit.folder)
        return []
    if not any((series.ids.tvdb, series.ids.tmdb, series.ids.tvmaze, series.ids.imdb)):
        return [SeasonFolderResult(s, None, ScanStatus.SKIPPED, videos=s.videos, remark=f"serie niet gevonden ({series.status.value})")
                for s in unit.seasons]
    return match_season_folders(service, series.ids, unit.seasons, order)


def _range_text(c: RangeCheck) -> tuple[str, ...]:
    actual = f"{c.actual[0]} - {c.actual[1]}" if c.actual else "-"
    extra = f"{c.without_year} zonder jaartal" if c.without_year else ""
    return (c.folder.relative, f"{c.expected[0]} - {c.expected[1]}", actual, str(c.count), "OK" if c.ok else "WIJKT AF", extra)


def _write_csv(path: str, headers, rows: list[tuple[str, ...]]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(("Scanpad",) + headers)
        writer.writerows(rows)


def _progress(index: int, total: int, folder: ScannedFolder) -> None:
    if sys.stderr.isatty():
        name = folder.name if len(folder.name) <= 60 else folder.name[:57] + "..."
        sys.stderr.write(f"\r[{index}/{total}] {name:<60}")
        sys.stderr.flush()


def _result(ident, unit: ScanUnit, kind: MediaKind, three_d: bool) -> FolderResult:
    if not unit.identify and unit.folder.role is FolderRole.FILE:
        return FolderResult(unit.folder, ScanStatus.SKIPPED, remark=unit.note)
    return identify_folder(ident, unit.folder, three_d=three_d, kind=kind, note=unit.note, use_ids=kind is MediaKind.SERIES)


def run_scan(args: argparse.Namespace, paths: list[str], service: MetadataQueryService, out: TextIO, config=None) -> int:
    ident = IdentificationService(service)
    kind = MediaKind.SERIES if args.soort == "series" else MediaKind.MOVIE
    with_seasons = bool(getattr(args, "seizoenen", False)) and kind is MediaKind.SERIES
    if getattr(args, "seizoenen", False) and not with_seasons:
        print("Let op: --seizoenen werkt alleen bij 'scan series'.", file=sys.stderr)
    order = SeasonOrder(getattr(args, "volgorde", SeasonOrder.OFFICIAL.value))
    exts = {"video_exts": config.video_exts, "subtitle_exts": config.subtitle_exts} if config is not None else {}
    units: list[tuple[str, ScanUnit]] = []
    checks: list[RangeCheck] = []
    for root in paths:
        entries = list(scan_media(root, max_depth=max(1, args.diepte), **exts))
        root_units = scan_units(entries, kind)
        units.extend((root, u) for u in root_units)
        checks.extend(check_ranges(entries, root_units))
    to_look_up = [u for _, u in units if u.identify]
    total = len(to_look_up)
    limit = total if args.max is None else max(0, args.max)

    results: list[tuple[str, FolderResult]] = []
    season_rows: list[tuple[str, FolderResult, SeasonFolderResult]] = []
    looked_up = 0
    for root, unit in units:
        if unit.identify:
            if looked_up >= limit:
                continue
            looked_up += 1
            _progress(looked_up, min(limit, total), unit.folder)
        result = _result(ident, unit, kind, args.soort == "3d")
        results.append((root, result))
        if with_seasons and unit.identify:
            season_rows.extend((root, result, s) for s in _seasons_for(service, result, unit, order))
    if looked_up and sys.stderr.isatty():
        sys.stderr.write("\r" + " " * 80 + "\r")

    rows = [_row(r) for _, r in results]
    if args.json:
        data = {
            "resultaten": [
                {"scanpad": root, "map": r.folder.relative, "pad": r.folder.path, "soort": r.folder.role.value,
                 "titel_uit_naam": r.folder.parsed.title if r.folder.parsed else None,
                 "jaar_uit_naam": r.folder.parsed.year if r.folder.parsed else None, "gevonden_titel": r.title, "jaar": r.year,
                 "imdb": r.ids.imdb, "tmdb": r.ids.tmdb, "tvdb": r.ids.tvdb, "status": r.status.value, "opmerking": r.remark}
                for root, r in results
            ],
            "jaarbereik": [
                {"map": c.folder.relative, "naam": list(c.expected), "werkelijk": list(c.actual) if c.actual else None,
                 "aantal": c.count, "zonder_jaartal": c.without_year, "klopt": c.ok}
                for c in checks
            ],
        }
        if with_seasons:
            data["seizoenen"] = [
                {"scanpad": root, "serie": series.folder.relative, "map": s.folder.name if s.folder else None,
                 "pad": s.folder.path if s.folder else None, "seizoen": s.number,
                 "tvdb": s.ids.get(ProviderName.TVDB), "tmdb": s.ids.get(ProviderName.TMDB), "tvmaze": s.ids.get(ProviderName.TVMAZE),
                 "jaar": s.year, "videos": s.videos, "afleveringen": s.episodes, "status": s.status.value, "opmerking": s.remark}
                for root, series, s in season_rows
            ]
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        for root in paths:
            print(f"Scanpad: {root}", file=out)
        shown = f"{looked_up} van {total} opgezocht" if looked_up < total else str(total)
        print(f"{NOUN[args.soort]}: {shown} (alleen namen gelezen, er is niets gewijzigd)\n", file=out)
        if rows:
            _print_table(HEADERS, rows, out)
        counts = {s: sum(1 for _, r in results if r.status is s) for s in ScanStatus}
        print("\n" + "  ".join(f"{s.value}: {n}" for s, n in counts.items() if n), file=out)
        if with_seasons:
            print(f"\nSeizoensmappen (volgorde {order.value}):\n", file=out)
            if season_rows:
                _print_table(SEASON_HEADERS, [_season_row(series, s) for _, series, s in season_rows], out)
                scounts = {st: sum(1 for *_, s in season_rows if s.status is st) for st in ScanStatus}
                print("\n" + "  ".join(f"{st.value}: {n}" for st, n in scounts.items() if n), file=out)
            else:
                print("(geen)", file=out)
        if checks:
            print("\nJaarbereik van genre-/collectiemappen (uit de namen eronder):\n", file=out)
            _print_table(("Map", "In naam", "Werkelijk", "Aantal", "Status", "Opmerking"), [_range_text(c) for c in checks], out)
    if args.csv:
        try:
            if with_seasons:
                _write_csv(args.csv, SEASON_HEADERS, [(root,) + _season_row(series, s) for root, series, s in season_rows])
            else:
                _write_csv(args.csv, HEADERS, [(root,) + _row(r) for root, r in results])
        except OSError as exc:
            print(f"Fout: CSV niet geschreven naar {args.csv}: {exc.strerror}", file=sys.stderr)
            return 2
        if not args.json:
            print(f"\nCSV geschreven: {args.csv}", file=out)
    if results and all(r.status is ScanStatus.ERROR for _, r in results):
        return 1
    return 0
