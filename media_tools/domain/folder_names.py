"""Titel, jaar en eventuele ID's uit een mapnaam halen. Puur, zonder bestandssysteem.

Ondersteunde vormen (en mengvormen daarvan)::

    The Matrix (1999)
    The Matrix - (1999) - {imdb-tt0133093}
    The Matrix (1999) [imdbid-tt0133093] [tmdbid-603]
    The.Matrix.1999.1080p.BluRay.x264
    Avatar (2009) 3D HSBS
    1917 (2019)                       -> titel '1917', jaar 2019
    2001 A Space Odyssey (1968)       -> titel '2001 A Space Odyssey', jaar 1968
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from media_tools.domain.models import ProviderIds, normalize_imdb_id

MIN_YEAR, MAX_YEAR = 1880, 2100

# Standaardextensies; in config.json te overschrijven met "video_exts" en "subtitle_exts".
DEFAULT_VIDEO_EXTS = (
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".mpg", ".mpeg", ".ts", ".flv", ".webm", ".3gp", ".3g2",
    ".m2ts", ".mts", ".mk3d", ".ogv", ".vob", ".divx", ".xvid", ".iso",
)
DEFAULT_SUBTITLE_EXTS = (".srt", ".sub", ".idx", ".ass", ".ssa")


def parse_extensions(value: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """'.mkv, mp4,.AVI' of ['.mkv', 'mp4'] -> ('.mkv', '.mp4', '.avi'). Lege onderdelen vallen weg."""
    parts = value.split(",") if isinstance(value, str) else list(value)
    out: list[str] = []
    for part in parts:
        ext = str(part).strip().casefold()
        if not ext:
            continue
        ext = ext if ext.startswith(".") else "." + ext
        if ext not in out:
            out.append(ext)
    return tuple(out)


# 'Season 01' mag ook midden in de naam staan: 'Battlestar Galactica Season 01 (2004) {imdb-...}'
_SEASON_NUMBER = re.compile(
    r"(?<![^\W_])(?:season|seizoen|seisoen|series|serie|staffel|saison|temporada|stagione|sezon)[\s._-]*(\d{1,3})(?!\d)",
    re.IGNORECASE,
)
_SHORT_SEASON = re.compile(r"(?<![^\W_])s(\d{1,3})(?![\de])(?![^\W_])", re.IGNORECASE)  # 'S01', niet 'S01E01'
_SPECIALS = re.compile(r"(?<![^\W_])(?:season[\s._-]*|seizoen[\s._-]*)?specials?(?![^\W_])", re.IGNORECASE)
_EXTRAS = re.compile(r"^(?:extras?|featurettes?|bonus|behind[\s._-]the[\s._-]scenes|deleted[\s._-]scenes|trailers?)\b", re.IGNORECASE)


def is_extras_folder(name: str) -> bool:
    return bool(_EXTRAS.match(name.strip()))


def season_number_from_folder(name: str) -> int | None:
    """'Season 01' -> 1, 'Seizoen 3 (2012)' -> 3, 'S02' -> 2, 'Series 1' -> 1, 'Specials' -> 0,
    ook met de serienaam ervoor: 'Battlestar Galactica Season 01 (2004) {imdb-...}' -> 1.
    ``None`` als de naam geen seizoen aanduidt (ook voor 'Extras')."""
    text, _ = _strip_ids(name.strip())
    # een seizoennummer gaat voor: 'Special Ops Lioness - 2023 - Seizoen 1' is seizoen 1, geen specials
    match = _SEASON_NUMBER.search(text)
    if match:
        return int(match.group(1))
    if _SPECIALS.search(text):
        return 0
    match = _SHORT_SEASON.search(text)
    return int(match.group(1)) if match else None

_ID_PATTERNS = {
    "imdb": re.compile(r"[\[{(]\s*imdb(?:id)?[-=: ]\s*(tt\d{7,})\s*[\]})]", re.I),
    "tmdb": re.compile(r"[\[{(]\s*tmdb(?:id)?[-=: ]\s*(\d+)\s*[\]})]", re.I),
    "tvdb": re.compile(r"[\[{(]\s*tvdb(?:id)?[-=: ]\s*(\d+)\s*[\]})]", re.I),
    "tvdbs": re.compile(r"[\[{(]\s*tvdbs(?:id)?[-=: ]\s*(\d+)\s*[\]})]", re.I),  # TVDB-seizoen-ID
}
_YEAR_RANGE = re.compile(r"[(\[]\s*((?:18|19|20)\d{2})\s*[-\u2013]\s*((?:18|19|20)\d{2})\s*[)\]]")
_BARE_IMDB = re.compile(r"\b(tt\d{7,})\b", re.I)
_BRACKETED_YEAR = re.compile(r"[(\[]\s*((?:18|19|20)\d{2})\s*[)\]]")
_LOOSE_YEAR = re.compile(r"(?<![\d])((?:18|19|20)\d{2})(?![\d])")
_RELEASE_TAGS = re.compile(
    r"\b(3d|h-?sbs|half-?sbs|full-?sbs|sbs|h-?ou|half-?ou|ou|tab|mvc|2160p|1080p|1080i|720p|480p|4k|uhd|hdr10?\+?|hdr|dv|"
    r"bluray|blu-ray|bdrip|brrip|bdremux|remux|web-?dl|webrip|web|hdtv|dvdrip|dvd|x264|x265|h\.?264|h\.?265|hevc|avc|"
    r"dts(?:-hd)?|truehd|atmos|ac3|aac|dd5\.?1|5\.1|7\.1|extended|unrated|directors\.?cut|remastered|proper|repack)\b",
    re.I,
)


@dataclass(frozen=True)
class ParsedName:
    raw: str
    title: str
    year: int | None
    ids: ProviderIds = field(default_factory=ProviderIds)
    tags: tuple[str, ...] = ()  # bijv. '3D', 'HSBS', '1080p'
    # '(1983 - 2026)': oudste en nieuwste film onder een genre- of collectiemap; nooit een filmjaar
    year_range: tuple[int, int] | None = None
    tvdb_season: int | None = None  # '{tvdbs-5951}': TVDB-seizoen-ID in de naam van een seizoensmap


class FolderRole(str, Enum):
    MEDIA = "media"    # map met direct een videobestand (of BDMV/VIDEO_TS): een film, seizoen, ...
    FILE = "bestand"   # los videobestand in een groeperingsmap
    GROUP = "groep"    # genre-, collectie- of serie-map: hierin wordt verder gezocht
    EMPTY = "leeg"     # map zonder video, ook niet in submappen
    ERROR = "fout"     # niet leesbaar of te diep


@dataclass(frozen=True)
class ScannedFolder:
    """Een map die bij het scannen is gevonden (alleen de naam is gelezen)."""

    path: str            # volledig pad van de map
    name: str            # mapnaam zoals op schijf
    relative: str        # pad ten opzichte van het scanpad, bijv. 'A-D\\Avatar (2009)'
    parsed: ParsedName | None = None
    error: str | None = None  # map kon niet worden gelezen
    role: FolderRole = FolderRole.MEDIA
    videos: int = 0  # aantal videobestanden direct in deze map
    subtitles: int = 0  # aantal ondertitelbestanden direct in deze map
    other_exts: tuple[str, ...] = ()  # lege map: extensies van de bestanden die er wél staan (ter controle)
    video_names: tuple[str, ...] = ()  # mediamap: namen van de videobestanden (alleen namen)
    subtitle_names: tuple[str, ...] = ()


def _strip_ids(text: str) -> tuple[str, ProviderIds]:
    found: dict[str, str] = {}
    for key, pattern in _ID_PATTERNS.items():
        match = pattern.search(text)
        if match:
            found[key] = match.group(1)
            text = pattern.sub(" ", text)
    if "imdb" not in found and (bare := _BARE_IMDB.search(text)):
        found["imdb"] = bare.group(1)
        text = _BARE_IMDB.sub(" ", text)
    ids = ProviderIds(
        imdb=normalize_imdb_id(found.get("imdb")),
        tmdb=int(found["tmdb"]) if "tmdb" in found else None,
        tvdb=int(found["tvdb"]) if "tvdb" in found else None,
    )
    return text, ids


def _clean_title(text: str) -> str:
    text = re.sub(r"[\[{(]\s*[\]})]", " ", text)  # lege haakjes na het weghalen van ID's/jaar
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(" -_.,;:").strip()


def _valid(year: str) -> bool:
    return MIN_YEAR <= int(year) <= MAX_YEAR


def season_id_from_name(name: str) -> int | None:
    match = _ID_PATTERNS["tvdbs"].search(name)
    return int(match.group(1)) if match else None


def parse_folder_name(name: str) -> ParsedName:
    parsed = _parse(name)
    season_id = season_id_from_name(name)
    if season_id is None:
        return parsed
    from dataclasses import replace

    return replace(parsed, tvdb_season=season_id)


def _parse(name: str) -> ParsedName:
    text, ids = _strip_ids(name)
    year_range: tuple[int, int] | None = None
    if (r := _YEAR_RANGE.search(text)) and _valid(r.group(1)) and _valid(r.group(2)):
        year_range = (int(r.group(1)), int(r.group(2)))
        title = _clean_title(text[: r.start()]) or _clean_title(text)
        return ParsedName(name, title, None, ids, (), year_range)
    # scene-stijl 'The.Matrix.1999.1080p': punten/underscores als spaties
    if " " not in text.strip() and (text.count(".") >= 2 or "_" in text):
        text = text.replace(".", " ").replace("_", " ")

    year: int | None = None
    title_part, rest = text, ""
    bracketed = [m for m in _BRACKETED_YEAR.finditer(text) if _valid(m.group(1))]
    if bracketed:
        m = bracketed[-1]
        year, title_part, rest = int(m.group(1)), text[: m.start()], text[m.end():]
    else:
        loose = [m for m in _LOOSE_YEAR.finditer(text) if _valid(m.group(1)) and m.start() > 0]
        if loose:
            # het laatste jaartal dat nog door titeltekst voorafgegaan wordt (niet '1917' als enige woord)
            m = loose[-1]
            year, title_part, rest = int(m.group(1)), text[: m.start()], text[m.end():]

    tags = [t.group(0) for t in _RELEASE_TAGS.finditer(rest)]
    # tags vóór het jaartal (bijv. 'Avatar 3D (2009)') ook weghalen, maar alleen aan het eind van de titel
    while True:
        m = re.search(r"[\s\-_.]+(" + _RELEASE_TAGS.pattern + r")\s*$", title_part, re.I)
        if not m or not title_part[: m.start()].strip():
            break
        tags.insert(0, m.group(1))
        title_part = title_part[: m.start()]
    title = _clean_title(title_part)
    if not title:  # bijv. mapnaam is alleen '1917': dan is dat de titel
        title, year = _clean_title(text), None
    return ParsedName(name, title, year, ids, tuple(tags))
