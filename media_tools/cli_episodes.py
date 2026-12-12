"""``media-id scan afleveringen "<seizoensmap>"``: bestanden in één seizoensmap naast de afleveringen bij TVDB.

Alleen-lezen. De serie komt uit de map erboven (op ID uit de mapnaam als dat erin staat), het
seizoennummer uit de naam van de seizoensmap (of ``--seizoen N``).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from typing import TextIO

from media_tools.application.services.episode_files import check_episode_files
from media_tools.application.services.episode_service import EpisodeService
from media_tools.application.services.folder_identification import ScanStatus, identify_folder
from media_tools.application.services.identification_service import IdentificationService
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import SeasonService
from media_tools.cli_scan import _print_table
from media_tools.domain.episode_names import parse_subtitle_filename, subtitle_belongs_to
from media_tools.domain.folder_names import DEFAULT_SUBTITLE_EXTS, DEFAULT_VIDEO_EXTS, FolderRole, ScannedFolder, parse_folder_name, season_number_from_folder
from media_tools.domain.models import LookupStatus, MediaKind, ProviderName, SeasonOrder
from media_tools.infrastructure.filesystem.folder_scanner import find_series_folders, list_media_files, season_folders


def _has_season_dirs(path: str) -> bool:
    try:
        return bool(season_folders(path))
    except OSError:
        return False

HEADERS = ("Bestand", "S", "Afl.", "Titel in naam", "Titel bij TVDB", "tvdbep", "Ondert.", "Status", "Opmerking")


def _row(r) -> tuple[str, ...]:
    p = r.parsed
    numbers = "+".join(f"{n:02d}" for n in p.episodes) if p.episodes else ""
    return (
        r.name,
        "" if p.season is None else f"{p.season:02d}",
        numbers,
        p.title or "",
        " / ".join(r.titles),
        " ".join(str(i) for i in r.tvdb_ids),
        ", ".join(r.subtitles),
        r.status.value,
        r.remark,
    )


def _ask_number(prompt: str, count: int, preset: int | None, out: TextIO, ask, hint: str) -> int | None:
    if preset is not None:
        choice = preset
    elif ask is None:
        print(hint, file=out)
        return None
    else:
        answer = ask(f"{prompt} (1-{count}, Enter = stoppen): ").strip()
        if not answer:
            print("Niets gekozen.", file=out)
            return None
        if not answer.isdigit():
            print(f"'{answer}' is geen nummer.", file=out)
            return None
        choice = int(answer)
    if not 1 <= choice <= count:
        print(f"Nummer {choice} bestaat niet (kies 1-{count}).", file=out)
        return None
    return choice


def _resolve(args, target: str, config, out: TextIO, ask) -> tuple[str, int] | None:
    """Van serienaam, seriemap of seizoensmap naar (seizoensmap, seizoennummer). ``None``: niets gekozen/fout."""
    target = target.rstrip("\\/") or target
    if os.path.isdir(target):
        number = season_number_from_folder(os.path.basename(target))
        if number is not None:  # een seizoensmap
            return target, args.seizoen if args.seizoen is not None else number
        if not _has_season_dirs(target):  # map zonder seizoensmappen: dan moet het seizoen erbij
            if args.seizoen is None:
                print(f"Fout: geen seizoennummer in '{os.path.basename(target)}'. Geef het op met --seizoen N.", file=sys.stderr)
                return None
            return target, args.seizoen
        series_path = target
    else:
        roots = config.paths("series") if config is not None else ()
        if not roots:
            print(f"Fout: '{target}' is geen map, en er staan geen seriepaden (media.series) in config.json om in te zoeken.", file=sys.stderr)
            return None
        matches = find_series_folders(roots, target)
        if not matches:
            print(f"Geen seriemap gevonden met '{target}' in de naam (gezocht in {', '.join(roots)}).", file=out)
            return None
        if len(matches) == 1:
            series_path = matches[0].path
        else:
            print(f"Seriemappen met '{target}' in de naam:\n", file=out)
            for nr, m in enumerate(matches, 1):
                print(f"  {nr:>3}  {m.name}", file=out)
            print(file=out)
            choice = _ask_number("Welke serie?", len(matches), args.keuze, out, ask, "Kies met --keuze N.")
            if choice is None:
                return None
            series_path = matches[choice - 1].path
    try:
        seasons = season_folders(series_path)
    except OSError as exc:
        print(f"Fout: {series_path} kan niet worden gelezen: {exc.strerror or exc}", file=sys.stderr)
        return None
    if not seasons:
        print(f"Geen seizoensmappen in {os.path.basename(series_path)}.", file=out)
        return None
    if args.seizoen is not None:
        hits = [e for n, e in seasons if n == args.seizoen]
        if len(hits) != 1:
            what = "geen" if not hits else f"{len(hits)}"
            print(f"Seizoen {args.seizoen}: {what} mappen in {os.path.basename(series_path)}"
                  + ("" if hits else f" (wel: {', '.join(str(n) for n, _ in seasons)})"), file=out)
            return None
        return hits[0].path, args.seizoen
    print(f"Seizoensmappen van {os.path.basename(series_path)}:\n", file=out)
    for nr, (n, e) in enumerate(seasons, 1):
        print(f"  {nr:>3}  seizoen {n:<3} {e.name}", file=out)
    print(file=out)
    choice = _ask_number("Welk seizoen? (volgnummer)", len(seasons), None, out, ask, "Kies een seizoen met --seizoen N.")
    if choice is None:
        return None
    print(file=out)
    n, e = seasons[choice - 1]
    return e.path, n


def run_episode_scan(args: argparse.Namespace, target: str, service: MetadataQueryService, out: TextIO, config=None, ask=None) -> int:
    resolved = _resolve(args, target, config, out, ask)
    if resolved is None:
        return 2
    folder, number = resolved
    order = SeasonOrder(args.volgorde)
    video_exts = config.video_exts if config is not None else DEFAULT_VIDEO_EXTS
    subtitle_exts = config.subtitle_exts if config is not None else DEFAULT_SUBTITLE_EXTS
    try:
        videos, subtitles = list_media_files(folder, video_exts, subtitle_exts)
    except OSError as exc:
        print(f"Fout: {folder} kan niet worden gelezen: {exc.strerror or exc}", file=sys.stderr)
        return 2

    series_path = os.path.dirname(folder)
    series_name = os.path.basename(series_path)
    series_folder = ScannedFolder(series_path, series_name, series_name, parse_folder_name(series_name), role=FolderRole.MEDIA)
    series = identify_folder(IdentificationService(service), series_folder, kind=MediaKind.SERIES, use_ids=True)
    if not any((series.ids.tvdb, series.ids.tmdb, series.ids.imdb)):
        print(f"Fout: serie '{series_name}' niet gevonden ({series.status.value}: {series.remark}).", file=sys.stderr)
        return 1

    season = SeasonService(service).season(series.ids, number, order)
    if season.status is not LookupStatus.FOUND or season.ambiguous:
        reason = "; ".join(season.warnings + season.notes) or season.status.value
        print(f"Fout: seizoen {number} niet eenduidig gevonden bij de providers ({reason}).", file=sys.stderr)
        return 1
    episodes = EpisodeService(service).episodes(season)
    provider = "tvdb" if ProviderName.TVDB in season.ids else next((p.value for p in season.ids), "provider")
    results, cov = check_episode_files(
        [(v.name, v.path) for v in videos], [s.name for s in subtitles], number, episodes.lines, series.ids.imdb, provider, episodes.extras,
    )

    if args.json:
        data = {
            "serie": {"map": series_name, "titel": series.title, "jaar": series.year, "imdb": series.ids.imdb,
                      "tmdb": series.ids.tmdb, "tvdb": series.ids.tvdb},
            "seizoen": {"nummer": number, "volgorde": order.value, "ids": {p.value: i for p, i in season.ids.items()}},
            "bestanden": [
                {"bestand": r.name, "seizoen": r.parsed.season, "afleveringen": list(r.parsed.episodes), "titel_in_naam": r.parsed.title,
                 "titels": list(r.titles), "tvdbep_in_naam": r.parsed.tvdb_episode, "tvdbep": list(r.tvdb_ids),
                 "deel": r.parsed.part, "cut": r.parsed.cut, "ondertitels": list(r.subtitles), "status": r.status.value,
                 "opmerking": r.remark}
                for r in results
            ],
            "dekking": {"verwacht": len(cov.expected), "gevonden": len(set(cov.covered) & set(cov.expected)),
                        "ontbreekt": list(cov.missing), "dubbel": {str(k): v for k, v in cov.duplicates.items()},
                        "onbekend": list(cov.extra), "zonder_nummer": cov.unparsed,
                        "dubbel_in_1_bestand": [list(x) for x in cov.in_one_file],
                        "in_delen": {str(k): v for k, v in cov.in_parts.items()},
                        "nog_niet_uitgezonden": list(cov.not_aired), "specials_in_map": list(cov.specials_here)},
        }
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        ids = " ".join(f"{k}={v}" for k, v in (("imdb", series.ids.imdb), ("tmdb", series.ids.tmdb), ("tvdb", series.ids.tvdb)) if v)
        season_ids = " ".join(f"{p.value}={i}" for p, i in season.ids.items())
        print(f"Serie:    {series.title} ({series.year or '?'})  {ids}", file=out)
        print(f"Seizoen:  {number} ({order.value})  {season_ids}", file=out)
        print(f"Map:      {folder}  (alleen namen gelezen, er is niets gewijzigd)\n", file=out)
        if results:
            _print_table(HEADERS, [_row(r) for r in results], out)
        else:
            print("(geen videobestanden)", file=out)
        counts = {s: sum(1 for r in results if r.status is s) for s in ScanStatus}
        print("\n" + "  ".join(f"{s.value}: {n}" for s, n in counts.items() if n), file=out)
        found = len(set(cov.covered) & set(cov.expected))
        print(f"\nAfleveringen: {found} van {len(cov.expected)} bij {provider} in {len(results)} bestanden"
              + (f"; {cov.summary()}" if cov.summary() else ""), file=out)
        orphan = [s.name for s in subtitles
                  if not any(subtitle_belongs_to(parse_subtitle_filename(s.name), v.name) for v in videos)]
        if orphan:
            print(f"Ondertitels zonder bijbehorende video: {', '.join(orphan)}", file=out)
    if args.csv:
        try:
            with open(args.csv, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(HEADERS)
                writer.writerows(_row(r) for r in results)
        except OSError as exc:
            print(f"Fout: CSV niet geschreven naar {args.csv}: {exc.strerror}", file=sys.stderr)
            return 2
        if not args.json:
            print(f"CSV geschreven: {args.csv}", file=out)
    return 0
