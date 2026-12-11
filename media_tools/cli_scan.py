"""``media-id scan films|3d``: mappen opsommen (alleen-lezen) en per map de ID's zoeken."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from typing import TextIO

from media_tools.application.services.folder_identification import FolderResult, ScanStatus, identify_folder
from media_tools.application.services.identification_service import IdentificationService
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.domain.folder_names import ScannedFolder
from media_tools.infrastructure.filesystem.folder_scanner import scan_folders

HEADERS = ("Map", "Gevonden titel", "Jaar", "IMDb", "TMDb", "TVDB", "Status", "Opmerking")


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


def _print_table(rows: list[tuple[str, ...]], out: TextIO) -> None:
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(HEADERS[:-1])]
    def fmt(cells):
        return "  ".join(c.ljust(w) for c, w in zip(cells, widths)) + "  " + cells[-1]
    print(fmt(HEADERS).rstrip(), file=out)
    print("  ".join("-" * w for w in widths) + "  " + "-" * len(HEADERS[-1]), file=out)
    for row in rows:
        print(fmt(row).rstrip(), file=out)


def _write_csv(path: str, rows: list[tuple[str, ...]], roots: list[tuple[str, FolderResult]]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(("Scanpad",) + HEADERS)
        for (root, _), row in zip(roots, rows):
            writer.writerow((root,) + row)


def _progress(index: int, total: int, folder: ScannedFolder) -> None:
    if sys.stderr.isatty():
        name = folder.name if len(folder.name) <= 60 else folder.name[:57] + "..."
        sys.stderr.write(f"\r[{index}/{total}] {name:<60}")
        sys.stderr.flush()


def run_scan(args: argparse.Namespace, paths: list[str], service: MetadataQueryService, out: TextIO) -> int:
    ident = IdentificationService(service)
    folders: list[tuple[str, ScannedFolder]] = []
    for root in paths:
        folders.extend((root, f) for f in scan_folders(root, max_depth=max(1, args.diepte)))
    found_total = len(folders)
    if args.max is not None:
        folders = folders[: max(0, args.max)]

    results: list[tuple[str, FolderResult]] = []
    for index, (root, folder) in enumerate(folders, 1):
        _progress(index, len(folders), folder)
        results.append((root, identify_folder(ident, folder, three_d=args.soort == "3d")))
    if folders and sys.stderr.isatty():
        sys.stderr.write("\r" + " " * 80 + "\r")

    rows = [_row(r) for _, r in results]
    if args.json:
        data = [{"scanpad": root, "map": r.folder.relative, "pad": r.folder.path, "titel_uit_map": r.folder.parsed.title if r.folder.parsed else None,
                 "jaar_uit_map": r.folder.parsed.year if r.folder.parsed else None, "gevonden_titel": r.title, "jaar": r.year,
                 "imdb": r.ids.imdb, "tmdb": r.ids.tmdb, "tvdb": r.ids.tvdb, "status": r.status.value, "opmerking": r.remark}
                for root, r in results]
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        for root in paths:
            print(f"Scanpad: {root}", file=out)
        shown = f"{len(folders)} van {found_total}" if len(folders) < found_total else str(found_total)
        print(f"Filmmappen: {shown} (alleen mapnamen gelezen, er is niets gewijzigd)\n", file=out)
        if rows:
            _print_table(rows, out)
        counts = {s: sum(1 for _, r in results if r.status is s) for s in ScanStatus}
        print("\n" + "  ".join(f"{s.value}: {n}" for s, n in counts.items() if n), file=out)
    if args.csv:
        try:
            _write_csv(args.csv, rows, results)
        except OSError as exc:
            print(f"Fout: CSV niet geschreven naar {args.csv}: {exc.strerror}", file=sys.stderr)
            return 2
        if not args.json:
            print(f"CSV geschreven: {args.csv}", file=out)
    if any(r.status is ScanStatus.ERROR and not r.title for _, r in results) and not any(r.title for _, r in results):
        return 1
    return 0
