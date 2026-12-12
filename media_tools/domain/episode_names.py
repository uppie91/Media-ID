"""Seizoen, aflevering(en), titel en extra's uit de naam van een afleveringsbestand. Puur, zonder netwerk
of bestandssysteem (spec §2.3.3 stap 2: multi-episodevorm, specials, delen en cuts).

Ondersteunde vormen (ook gemengd)::

    Buck Rogers in the 25th Century - S01E06 - The Plot to Kill a City (1) - (1979) - {imdb-tt0078579} - {tvdbep-147886}.mkv
    Show.S01E01.Pilot.1080p.WEB-DL.mkv        Show - 1x01 - Pilot.mkv          Episode 5.mkv / Aflevering 5.mkv
    S01E01E02 / S01E01-E02 / S01E01-02 / S01E01-S01E02 / 1x01-02   -> dubbele aflevering (1, 2)
    Show - S00E05 - Christmas Special.mkv     Show - 2010-12-25 - Special.mkv   -> special
    ... Part 1 / Deel 2 / pt1 / (1)           ... Extended / Director's Cut     -> deel / cut

Ondertitels: ``Video.nl.srt``, ``Video.en.forced.srt``, ``Video.eng.sdh.srt`` -> taal en bijbehorende video.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from media_tools.domain.folder_names import _RELEASE_TAGS
from media_tools.domain.models import normalize_imdb_id

_SEP = r"[\s._-]*"
# S01E01, met eventueel extra afleveringen: E02 / -E02 / -02 / -S01E02. Een los getal telt alleen
# als extra aflevering als het streepje er direct tegenaan staat ('S01E01-02'); na ' - ' is het
# het begin van de titel ('S04E21 - 47 Seconds', 'S02E02 - 5 O'Clock Charlie').
_MORE = (
    r"(?:" + _SEP + r"e"                                              # E02, .E02
    r"|" + _SEP + r"-" + _SEP + r"(?:s\d{1,3}" + _SEP + r")?e"          # -E02, - E02, -S01E02
    r"|-(?:s\d{1,3}" + _SEP + r"e)?"                                   # -02 (direct ertegenaan)
    r")\d{1,4}(?!\d)"
)
_SXE = re.compile(
    r"(?<![a-z0-9])s(?P<s>\d{1,3})" + _SEP + r"e(?P<e>\d{1,4})(?P<more>(?:" + _MORE + r")*)(?![a-z0-9])",
    re.IGNORECASE,
)
_NXN = re.compile(
    r"(?<![a-z0-9])(?P<s>\d{1,2})x(?P<e>\d{2,3})(?P<more>(?:-(?:\d{1,2}x)?\d{2,3}|\s*-\s*\d{1,2}x\d{2,3})*)(?![a-z0-9])",
    re.IGNORECASE,
)
_WORD_EPISODE = re.compile(r"(?<![a-z0-9])(?:episode|aflevering|afl|ep|e)[\s._-]*(?P<e>\d{1,4})(?![0-9])", re.IGNORECASE)
_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-.](\d{2})[-.](\d{2})(?!\d)")
_YEAR = re.compile(r"[(\[]\s*((?:19|20)\d{2})\s*[)\]]")
_IDS = {
    "imdb": re.compile(r"[\[{(]\s*imdb(?:id)?[-=: ]\s*(tt\d{7,})\s*[\]})]", re.I),
    "tvdbep": re.compile(r"[\[{(]\s*tvdbep(?:id)?[-=: ]\s*(\d+)\s*[\]})]", re.I),
    "tmdbep": re.compile(r"[\[{(]\s*tmdbep(?:id)?[-=: ]\s*(\d+)\s*[\]})]", re.I),
}
_ANY_ID = re.compile(r"[\[{]\s*[a-z]+(?:id)?[-=: ]\s*[a-z0-9]+\s*[\]}]", re.I)
_PART = re.compile(r"(?:\b(?:part|deel|pt)[\s._-]*(\d{1,2})\b|\((\d{1,2})\)\s*$)", re.I)
_CUT = re.compile(r"\b(extended(?:[\s._-]cut)?|director'?s[\s._-]cut|uncut|unrated|theatrical(?:[\s._-]cut)?)\b", re.I)
_SPECIALS_WORD = re.compile(r"\b(?:specials?|season[\s._-]*0+)\b", re.I)

SUBTITLE_FLAGS = {"forced", "sdh", "cc", "hi", "default"}


@dataclass(frozen=True)
class ParsedEpisode:
    raw: str                        # bestandsnaam zoals gegeven
    season: int | None              # None: niet in de naam (gebruik de seizoensmap)
    episodes: tuple[int, ...]       # () = geen afleveringsnummer gevonden; (1, 2) = dubbele aflevering
    title: str | None = None
    series: str | None = None       # tekst vóór het afleveringsnummer
    year: int | None = None         # '(1979)': meestal het jaar van de serie
    imdb: str | None = None
    tvdb_episode: int | None = None  # '{tvdbep-147886}'
    tmdb_episode: int | None = None
    part: int | None = None         # 'Part 1', '(1)'
    cut: str | None = None          # 'Extended', "Director's Cut"
    aired: str | None = None        # datum in de naam (JJJJ-MM-DD), bijv. bij specials
    special: bool = False

    @property
    def multi(self) -> bool:
        return len(self.episodes) > 1


def _numbers(first: str, more: str, range_ok: bool = True) -> tuple[int, ...]:
    """'01' + '-E02' -> (1, 2); '01' + '-03' -> (1, 2, 3) (bereik); '01' + 'E02E03' -> (1, 2, 3)."""
    start = int(first)
    extra = [int(n) for n in re.findall(r"(\d{1,4})(?!\d)", re.sub(r"s\d{1,3}" + _SEP + "e", "e", more, flags=re.I))]
    if not extra:
        return (start,)
    dashed = more.strip(" ._").startswith("-")
    if range_ok and dashed and len(extra) == 1 and start < extra[0] <= start + 10:
        return tuple(range(start, extra[0] + 1))
    out = [start]
    for n in extra:
        if n not in out:
            out.append(n)
    return tuple(out)


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    return text.strip(" -_.,;:")


def _strip(text: str) -> str:
    text = _ANY_ID.sub(" ", text)
    text = _YEAR.sub(" ", text)
    text = _DATE.sub(" ", text)
    return text


def _title_from(rest: str) -> str | None:
    rest = _strip(rest)
    if " - " not in rest and " " not in rest.strip() and ("." in rest or "_" in rest):
        rest = rest.replace(".", " ").replace("_", " ")  # scene-stijl
    segments = [_clean(s) for s in re.split(r"\s+-\s+", rest)]
    segments = [s for s in segments if s]
    if not segments:
        return None
    title = segments[0]
    tag = _RELEASE_TAGS.search(title)
    if tag:
        title = _clean(title[: tag.start()])
    return title or None


def parse_episode_filename(name: str, default_season: int | None = None) -> ParsedEpisode:
    stem = os.path.splitext(name)[0] if os.path.splitext(name)[1].lower() in _KNOWN_EXTS else name
    ids = {k: (m.group(1) if (m := p.search(stem)) else None) for k, p in _IDS.items()}
    date = _DATE.search(stem)
    aired = f"{date.group(1)}-{date.group(2)}-{date.group(3)}" if date else None
    year_match = _YEAR.search(stem)
    year = int(year_match.group(1)) if year_match else None
    work = _ANY_ID.sub(lambda m: " " * len(m.group(0)), stem)  # ID's niet als afleveringsnummer lezen

    season: int | None = None
    episodes: tuple[int, ...] = ()
    before, after = work, ""
    match = _SXE.search(work)
    if match:
        season, episodes = int(match.group("s")), _numbers(match.group("e"), match.group("more"))
    else:
        match = _NXN.search(work)
        if match:
            season, episodes = int(match.group("s")), _numbers(match.group("e"), match.group("more"))
        else:
            match = _WORD_EPISODE.search(_DATE.sub(" ", work))
            if match:
                episodes = (int(match.group("e")),)
    if match:
        before, after = work[: match.start()], work[match.end():]
    elif date:
        before, after = work[: date.start()], work[date.end():]

    title = _title_from(after) if (match or date) else None
    series = _clean(_strip(before).replace(".", " ").replace("_", " ")) or None if (match or date) else None
    if season is None:
        season = default_season
    special = season == 0 or bool(date and not episodes) or bool(_SPECIALS_WORD.search(stem) and season in (None, 0))

    part = None
    if title and (p := _PART.search(title)):
        part = int(p.group(1) or p.group(2))
    elif (p := _PART.search(_strip(after))) is not None:
        part = int(p.group(1) or p.group(2))
    cut = _CUT.search(stem)
    return ParsedEpisode(
        raw=name,
        season=season,
        episodes=episodes,
        title=title,
        series=series,
        year=year,
        imdb=normalize_imdb_id(ids["imdb"]),
        tvdb_episode=int(ids["tvdbep"]) if ids["tvdbep"] else None,
        tmdb_episode=int(ids["tmdbep"]) if ids["tmdbep"] else None,
        part=part,
        cut=cut.group(1).replace("_", " ").replace(".", " ") if cut else None,
        aired=aired,
        special=special,
    )


# --- ondertitels -----------------------------------------------------------------------------

_KNOWN_EXTS = {
    ".mkv", ".mk3d", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".vob", ".iso",
    ".webm", ".flv", ".ogv", ".divx", ".xvid", ".3gp", ".3g2", ".srt", ".sub", ".idx", ".ass", ".ssa",
}


@dataclass(frozen=True)
class ParsedSubtitle:
    raw: str
    video_stem: str             # naam van de bijbehorende video zonder extensie
    language: str | None        # 'nl', 'en', 'eng', ...
    flags: tuple[str, ...] = ()  # 'forced', 'sdh', ...


def parse_subtitle_filename(name: str) -> ParsedSubtitle:
    stem = os.path.splitext(name)[0]
    parts = stem.split(".")
    flags: list[str] = []
    language: str | None = None
    while len(parts) > 1:
        last = parts[-1].strip().lower()
        if last in SUBTITLE_FLAGS:
            flags.insert(0, last)
        elif language is None and re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2})?", last):
            language = last
        else:
            break
        parts.pop()
    return ParsedSubtitle(name, ".".join(parts), language, tuple(flags))


def subtitle_belongs_to(subtitle: ParsedSubtitle, video_name: str) -> bool:
    return os.path.splitext(video_name)[0].casefold() == subtitle.video_stem.casefold()
