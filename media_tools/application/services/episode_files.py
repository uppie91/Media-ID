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
from datetime import datetime

from media_tools.application.services.episode_service import EpisodeLine
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.domain.episode_names import (
    ParsedEpisode,
    parse_episode_filename,
    parse_subtitle_filename,
    subtitle_belongs_to,
)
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


_PART_SUFFIX = re.compile(
    r"[\s,:;-]*(?:\(\s*(?:part\s*)?\d{1,2}\s*\)|\b(?:part|pt\.?|deel)\s*(?:\d{1,2}|one|two|three|four|i{1,3}|iv)\b)\s*$",
    re.IGNORECASE,
)


def base_title(title: str | None) -> str:
    """Titel zonder deelaanduiding: 'Awakening (2)' en 'Awakening, Part 1' -> 'awakening'."""
    if not title:
        return ""
    return normalize_title(_PART_SUFFIX.sub("", title.strip()))


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()  # lokale datum


@dataclass(frozen=True)
class Coverage:
    expected: tuple[int, ...]
    covered: tuple[int, ...]
    missing: tuple[int, ...]                  # echt ontbrekend (uitgezonden, niet verklaard)
    extra: tuple[int, ...]                    # nummers in bestanden die de provider niet kent
    duplicates: dict[int, int] = field(default_factory=dict)  # nummer -> aantal bestanden
    unparsed: int = 0                         # bestanden zonder afleveringsnummer
    other_season: int = 0                     # bestanden met een ander seizoen in de naam
    multi: int = 0                            # bestanden met meer dan één aflevering
    in_one_file: tuple[tuple[int, int], ...] = ()  # (n, n+1): waarschijnlijk dubbele aflevering in één bestand
    in_parts: dict[int, int] = field(default_factory=dict)  # nummer -> aantal delen ('(1)', '(2)')
    not_aired: tuple[int, ...] = ()           # bij de provider, maar nog niet uitgezonden
    known_extras: tuple[int, ...] = ()        # seizoen 0: bestanden die volgens het filter extra's zijn
    specials_here: tuple[str, ...] = ()       # 'SxxE00'-bestanden in een gewone seizoensmap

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
        if self.in_one_file:
            parts.append("waarschijnlijk dubbel in 1 bestand: " + ", ".join(f"E{a:02d}+E{b:02d}" for a, b in self.in_one_file))
        if self.in_parts:
            parts.append("in delen: " + ", ".join(f"E{n:02d} ({c} delen)" for n, c in sorted(self.in_parts.items())))
        if self.not_aired:
            parts.append(f"nog niet uitgezonden: {_ranges(self.not_aired)}")
        if self.known_extras:
            parts.append(f"{len(self.known_extras)} bestand(en) zijn volgens het filter extra's: {_ranges(self.known_extras)}")
        return "; ".join(parts)


def coverage(
    names: tuple[str, ...],
    season: int,
    expected: tuple[int, ...],
    titles: dict[int, str] | None = None,
    aired: dict[int, str] | None = None,
    known_extra: tuple[int, ...] = (),
    today: str | None = None,
) -> Coverage:
    """Welke afleveringsnummers de bestanden dekken, naast ``expected`` (de provider).

    ``titles``/``aired``: per nummer de officiële titel en uitzenddatum. Daarmee worden verklaard:
    een ontbrekend nummer dat het tweede deel is van de aflevering ervoor (zelfde basistitel, dus
    waarschijnlijk dubbel in één bestand) en afleveringen die nog niet zijn uitgezonden.
    ``known_extra``: nummers die de provider wel kent maar niet verwacht (extra's in seizoen 0).
    """
    titles = titles or {}
    aired = aired or {}
    today = today or _today()
    files: dict[int, list] = {}
    unparsed = other = multi = 0
    specials_here: list[str] = []
    for name in names:
        parsed = parse_episode_filename(name, default_season=season)
        if not parsed.episodes:
            unparsed += 1
            continue
        if parsed.season is not None and parsed.season != season:
            other += 1
            continue
        if season != 0 and parsed.episodes == (0,):
            specials_here.append(name)
            continue
        multi += parsed.multi
        for n in parsed.episodes:
            files.setdefault(n, []).append(parsed)
    covered = tuple(sorted(files))
    exp = set(expected)

    duplicates: dict[int, int] = {}
    in_parts: dict[int, int] = {}
    for n, parsed_list in files.items():
        if len(parsed_list) < 2:
            continue
        parts = [p.part for p in parsed_list]
        if all(p is not None for p in parts) and len(set(parts)) == len(parts) and not any(p.multi for p in parsed_list):
            in_parts[n] = len(parts)  # 'Broken (1)' en 'Broken (2)': één aflevering in delen
        else:
            duplicates[n] = len(parsed_list)

    single = {n for n, lst in files.items() if any(not p.multi for p in lst)}
    missing, in_one_file, not_aired = [], [], []
    explained: set[int] = set()
    for n in sorted(exp - set(covered)):
        prev = n - 1
        if (prev in single or prev in explained) and base_title(titles.get(n)) and base_title(titles.get(n)) == base_title(titles.get(prev)):
            in_one_file.append((prev, n))
            explained.add(n)
        elif aired.get(n) and aired[n][:10] > today:
            not_aired.append(n)
        else:
            missing.append(n)
    known = set(known_extra)
    return Coverage(
        tuple(sorted(exp)), covered, tuple(missing), tuple(sorted(set(covered) - exp - known)),
        duplicates, unparsed, other, multi, tuple(in_one_file), in_parts, tuple(not_aired),
        tuple(sorted(set(covered) & known - exp)), tuple(specials_here),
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
    extras: tuple[EpisodeLine, ...] = (),
) -> tuple[list[EpisodeFileResult], Coverage]:
    """``videos``: (naam, pad). ``lines``: afleveringen van dit seizoen (EpisodeService).
    ``extras``: seizoen 0, wat het specials-filter als extra's ziet. Een bestand daarvan is bekend
    (niet 'bestaat niet'), maar een ontbrekende extra wordt niet gemeld. Laat het filter geen
    enkele echte special over (bijv. tekenfilmspecials korter dan 40 minuten), dan telt alles."""
    if extras and not lines:
        lines, extras = tuple(sorted(extras, key=lambda ln: ln.number)), ()
    expected_numbers = tuple(ln.number for ln in lines)
    lines = tuple(lines) + tuple(extras)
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
        if unknown == [0] and season != 0:
            if status is ScanStatus.OK:
                status = ScanStatus.CHECK
            remarks.append("special (E00) in seizoensmap; hoort bij seizoen 0")
        elif unknown:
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
        parts = [results[i].parsed.part for i in idx]
        if len(idx) > 1 and all(pt is not None for pt in parts) and len(set(parts)) == len(parts) \
                and not any(results[i].parsed.multi for i in idx):
            continue  # één aflevering in delen: 'Broken (1)' en 'Broken (2)'
        if len(idx) > 1:
            for i in idx:
                r = results[i]
                others = ", ".join(results[j].name for j in idx if j != i)
                note = f"E{n:02d} ook in: {others}"
                status = r.status if r.status in (ScanStatus.ERROR, ScanStatus.MISMATCH) else ScanStatus.CHECK
                results[i] = EpisodeFileResult(r.name, r.path, r.parsed, status, r.tvdb_ids, r.titles, r.subtitles,
                                               "; ".join(x for x in (r.remark, note) if x))
    cov = coverage(
        tuple(n for n, _ in videos), season, expected_numbers,
        {ln.number: ln.title for ln in lines if ln.title}, {ln.number: ln.aired for ln in lines if ln.aired},
        known_extra=tuple(ln.number for ln in extras),
    )
    for first, second in cov.in_one_file:
        for i in owners.get(first, ()):
            r = results[i]
            note = f"waarschijnlijk ook E{second:02d} '{by_number[second].title}' (dubbele aflevering in 1 bestand)"
            results[i] = EpisodeFileResult(r.name, r.path, r.parsed, r.status, r.tvdb_ids, r.titles, r.subtitles,
                                           "; ".join(x for x in (r.remark, note) if x))
    return sorted(results, key=lambda r: (min(numbers_per_file.get(r.path) or (10**6,)), r.name.casefold())), cov
