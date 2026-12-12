"""Afleveringsbestanden in een seizoensmap naast de afleveringen bij de provider leggen. Alleen-lezen.

- Telt afleveringsnummers, niet bestanden: een dubbele aflevering (S01E01E02) dekt twee nummers.
- Controleert ID's in de bestandsnaam: ``{tvdbep-N}`` tegen het TVDB-afleverings-ID van dat nummer
  (en zegt bij welke aflevering het ID wél hoort), ``{imdb-tt...}`` tegen de serie (of de aflevering).
- Controleert de titel in de naam tegen de officiële titel (TVDB, originele taal).
Er wordt niets hernoemd; dat is een latere stap met preview en bevestiging.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from media_tools.application.services.episode_service import EpisodeLine
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.domain.episode_names import ParsedEpisode, parse_episode_filename, parse_subtitle_filename, subtitle_belongs_to
from media_tools.domain.titles import normalize_title, titles_match


def _ranges(numbers) -> str:
    """[1, 2, 3, 5] -> 'E01-E03, E05'."""
    numbers = sorted(set(numbers))
    out, start, prev = [], None, None
    for n in numbers + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(f"E{start:02d}" if start == prev else f"E{start:02d}-E{prev:02d}")
            start = prev = n
    return ", ".join(out)


@dataclass(frozen=True)
class Coverage:
    expected: tuple[int, ...]
    covered: tuple[int, ...]
    missing: tuple[int, ...]
    extra: tuple[int, ...]                    # nummers in bestanden die de provider niet kent
    duplicates: dict[int, int] = field(default_factory=dict)  # nummer -> aantal bestanden
    unparsed: int = 0                         # bestanden zonder afleveringsnummer
    other_season: int = 0                     # bestanden met een ander seizoen in de naam
    multi: int = 0                            # bestanden met meer dan één aflevering

    @property
    def complete(self) -> bool:
        return not (self.missing or self.extra or self.duplicates or self.unparsed or self.other_season)

    def summary(self) -> str:
        parts = []
        if self.missing:
            parts.append(f"ontbreekt: {_ranges(self.missing)}")
        if self.duplicates:
            parts.append("dubbel: " + ", ".join(f"E{n:02d} ({c}x)" for n, c in sorted(self.duplicates.items())))
        if self.extra:
            parts.append(f"onbekend bij provider: {_ranges(self.extra)}")
        if self.unparsed:
            parts.append(f"{self.unparsed} bestand(en) zonder afleveringsnummer")
        if self.other_season:
            parts.append(f"{self.other_season} bestand(en) met ander seizoen in de naam")
        if self.multi:
            parts.append(f"{self.multi} bestand(en) met meerdere afleveringen")
        return "; ".join(parts)


def coverage(names: tuple[str, ...], season: int, expected: tuple[int, ...]) -> Coverage:
    counts: dict[int, int] = {}
    unparsed = other = multi = 0
    for name in names:
        parsed = parse_episode_filename(name, default_season=season)
        if not parsed.episodes:
            unparsed += 1
            continue
        if parsed.season is not None and parsed.season != season:
            other += 1
            continue
        multi += parsed.multi
        for n in parsed.episodes:
            counts[n] = counts.get(n, 0) + 1
    covered = tuple(sorted(counts))
    exp = set(expected)
    return Coverage(
        tuple(sorted(exp)), covered, tuple(sorted(exp - set(covered))), tuple(sorted(set(covered) - exp)),
        {n: c for n, c in counts.items() if c > 1}, unparsed, other, multi,
    )


# --- per bestand ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EpisodeFileResult:
    name: str
    path: str
    parsed: ParsedEpisode
    status: ScanStatus
    tvdb_ids: tuple[int, ...] = ()       # officiële TVDB-afleverings-ID's van de gelezen nummers
    titles: tuple[str, ...] = ()         # officiële titels
    subtitles: tuple[str, ...] = ()      # talen van de bijbehorende ondertitels ('nl', 'en forced', '?')
    remark: str = ""


def _title_ok(name_title: str | None, official: list[str]) -> bool:
    if not name_title or not official:
        return True
    if any(titles_match(name_title, t) for t in official):
        return True
    part = re.compile(r"\((\d{1,2})\)\s*$")

    def split(t: str) -> tuple[str, str | None]:
        m = part.search(t)
        return normalize_title(t[: m.start()] if m else t), (m.group(1) if m else None)

    a, a_part = split(name_title)
    for t in official:
        b, b_part = split(t)
        if a_part and b_part and a_part != b_part:
            continue  # 'Titel (1)' is niet 'Titel (2)'
        if a == b or (a and b and (a in b or b in a)):
            return True
    return False


def check_episode_files(
    videos: list[tuple[str, str]],
    subtitles: list[str],
    season: int,
    lines: tuple[EpisodeLine, ...],
    series_imdb: str | None,
    provider: str = "tvdb",
) -> tuple[list[EpisodeFileResult], Coverage]:
    """``videos``: (naam, pad). ``lines``: afleveringen van dit seizoen (EpisodeService)."""
    by_number = {ln.number: ln for ln in lines}
    by_tvdb = {ln.ids.get("tvdb"): ln for ln in lines if ln.ids.get("tvdb")}
    by_aired = {}
    for ln in lines:
        if ln.aired:
            by_aired.setdefault(ln.aired, []).append(ln)
    parsed_subs = [parse_subtitle_filename(s) for s in subtitles]

    results: list[EpisodeFileResult] = []
    numbers_per_file: dict[str, tuple[int, ...]] = {}
    for name, path in videos:
        parsed = parse_episode_filename(name, default_season=season)
        numbers = parsed.episodes
        remarks: list[str] = []
        if not numbers and parsed.aired and len(by_aired.get(parsed.aired, [])) == 1:
            numbers = (by_aired[parsed.aired][0].number,)
            remarks.append(f"nummer via uitzenddatum {parsed.aired}")
        numbers_per_file[path] = numbers
        subs = tuple(
            " ".join([s.language or os.path.splitext(s.raw)[1].lstrip(".").lower() or "?", *s.flags])
            for s in parsed_subs if subtitle_belongs_to(s, name)
        )
        if not numbers:
            results.append(EpisodeFileResult(name, path, parsed, ScanStatus.ERROR, subtitles=subs, remark="geen afleveringsnummer in de naam"))
            continue
        status = ScanStatus.OK
        if parsed.season is not None and parsed.season != season:
            status = ScanStatus.CHECK
            remarks.append(f"seizoen {parsed.season} in de naam, map is seizoen {season}")
        known = [by_number[n] for n in numbers if n in by_number]
        unknown = [n for n in numbers if n not in by_number]
        if unknown:
            status = ScanStatus.ERROR
            remarks.append(f"{_ranges(unknown)} bestaat niet bij {provider}")
        tvdb_ids = tuple(ln.ids["tvdb"] for ln in known if ln.ids.get("tvdb"))
        titles = tuple(ln.title for ln in known if ln.title)

        if parsed.tvdb_episode is not None and known:
            if parsed.tvdb_episode in tvdb_ids:
                remarks.append("tvdbep klopt")
            else:
                status = ScanStatus.MISMATCH
                other = by_tvdb.get(parsed.tvdb_episode)
                where = f"hoort bij E{other.number:02d} '{other.title}'" if other else "niet in dit seizoen"
                remarks.append(f"tvdbep-{parsed.tvdb_episode} {where}; E{known[0].number:02d} is tvdbep-{known[0].ids.get('tvdb')}")
        if parsed.imdb is not None:
            episode_imdbs = {ln.ids.get("imdb") for ln in known}
            if series_imdb and parsed.imdb == series_imdb:
                remarks.append("imdb (serie) klopt")
            elif parsed.imdb in episode_imdbs:
                remarks.append("imdb is het ID van de aflevering")
            else:
                status = ScanStatus.MISMATCH
                remarks.append(f"imdb {parsed.imdb} is niet de serie ({series_imdb or '?'})")
        if not _title_ok(parsed.title, list(titles)):
            if status is ScanStatus.OK:
                status = ScanStatus.CHECK
            remarks.append(f"titel bij {provider}: {' / '.join(titles)}")
        if parsed.multi:
            remarks.insert(0, f"dubbele aflevering {_ranges(numbers)}")
        results.append(EpisodeFileResult(name, path, parsed, status, tvdb_ids, titles, subs, "; ".join(remarks)))

    # een nummer in meer dan één bestand
    owners: dict[int, list[int]] = {}
    for i, r in enumerate(results):
        for n in numbers_per_file.get(r.path, ()):
            owners.setdefault(n, []).append(i)
    for n, idx in owners.items():
        if len(idx) > 1:
            for i in idx:
                r = results[i]
                others = ", ".join(results[j].name for j in idx if j != i)
                note = f"E{n:02d} ook in: {others}"
                status = r.status if r.status in (ScanStatus.ERROR, ScanStatus.MISMATCH) else ScanStatus.CHECK
                results[i] = EpisodeFileResult(r.name, r.path, r.parsed, status, r.tvdb_ids, r.titles, r.subtitles,
                                               "; ".join(x for x in (r.remark, note) if x))
    cov = coverage(tuple(n for n, _ in videos), season, tuple(by_number))
    return sorted(results, key=lambda r: (min(numbers_per_file.get(r.path) or (10**6,)), r.name.casefold())), cov
