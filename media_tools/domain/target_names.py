"""Doelnamen voor mappen en mediabestanden, en of een huidige naam al volledig is. Puur.

Films en 3D (map én videobestand)::

    Ballerina (2025) [imdbid-tt7181546]
    Ballerina (2025) [imdbid-tt7181546].mkv

Bij 3D krijgt alleen het videobestand "3D" achter de titel (besluit 12-12-2026)::

    Avatar 3D (2009) [imdbid-tt0499549].mkv

Series (hoofdmap), zelfde haken::

    Bones (2005) [imdbid-tt0460627]
"""

from __future__ import annotations

import re
import unicodedata
from itertools import pairwise

WINDOWS_FORBIDDEN = set('<>:"/\\|?*')

_MOVIE_COMPLETE = re.compile(r"^(?P<title>\S.*?) \((?P<year>(?:18|19|20)\d{2})\) \[imdbid-(?P<imdb>tt\d{7,})\]$")


def safe_title(title: str) -> str:
    """Titel die als Windows-map- of bestandsnaam kan: ':' wordt een spatie, verboden tekens '_'."""
    text = unicodedata.normalize("NFC", title or "")
    text = text.replace(":", " ").replace("/", " ").replace("\\", " ")
    text = "".join(ch for ch in text if ch >= " ")
    text = "".join("_" if ch in WINDOWS_FORBIDDEN else ch for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.rstrip(". ")


def _base(title: str, year: int | None) -> str:
    base = safe_title(title)
    return f"{base} ({year})" if year else base


def movie_folder_name(title: str, year: int | None, imdb: str | None) -> str:
    base = _base(title, year)
    return f"{base} [imdbid-{imdb}]" if imdb else base


def movie_file_name(title: str, year: int | None, imdb: str | None, ext: str, three_d: bool = False) -> str:
    ext = ext if not ext or ext.startswith(".") else "." + ext
    return movie_folder_name(three_d_title(title) if three_d else title, year, imdb) + ext.lower()


_3D_END = re.compile(r"(?:^|[\s._-])3D$", re.IGNORECASE)
_YEAR_PART = re.compile(r"^(?P<title>.*?)(?P<rest> \((?:18|19|20)\d{2}\).*)$")


def three_d_title(title: str) -> str:
    """'Avatar' -> 'Avatar 3D'; een titel die al op 3D eindigt blijft zo."""
    text = (title or "").rstrip()
    return text if _3D_END.search(text) else f"{text} 3D"


def video_stem_for_folder(folder_name: str, three_d: bool = False) -> str:
    """Hoe het videobestand (zonder extensie) bij deze mapnaam hoort te heten.
    Films: gelijk aan de map. 3D: '3D' achter de titel, vóór het jaartal."""
    if not three_d:
        return folder_name
    match = _YEAR_PART.match(folder_name)
    if not match:
        return three_d_title(folder_name)
    return three_d_title(match["title"]) + match["rest"]


def series_folder_name(title: str, year: int | None, imdb: str | None) -> str:
    return movie_folder_name(title, year, imdb)


def name_problems(name: str) -> list[str]:
    """Wat er aan een map- of bestandsnaam (zonder extensie) ontbreekt t.o.v. het doelformaat.
    Leeg = volledig (titel, jaartal en IMDb-ID in de juiste opmaak)."""
    if _MOVIE_COMPLETE.match(name):
        return []
    problems = []
    if not re.search(r"\((?:18|19|20)\d{2}\)", name):
        problems.append("geen jaartal")
    if not re.search(r"tt\d{7,}", name, re.IGNORECASE):
        problems.append("geen IMDb-ID")
    if not problems:
        problems.append("opmaak wijkt af (verwacht 'Titel (Jaar) [imdbid-tt…]')")
    return problems


# --- seizoenen en afleveringen -------------------------------------------------------------
#
#     Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]
#     Bones - S01E01 - Pilot - (2005) - [imdbid-tt0756254] - [tvdbep-305813].mkv
#
# Zelfde opbouw als in de oude app, maar met rechte haken (besluit 12-12-2026).

_SEASON_COMPLETE = re.compile(
    r"^\S.*? Season (?P<n>\d{2,3}) \((?:18|19|20)\d{2}\) \[imdbid-tt\d{7,}\] \[tvdbs-\d+\]$")


def season_folder_name(series_title: str, number: int, year: int | None, imdb: str | None, tvdb_season: int | None) -> str:
    name = f"{safe_title(series_title)} Season {number:02d}"
    if year:
        name += f" ({year})"
    if imdb:
        name += f" [imdbid-{imdb}]"
    if tvdb_season:
        name += f" [tvdbs-{tvdb_season}]"
    return name


def season_name_problems(name: str) -> list[str]:
    if _SEASON_COMPLETE.match(name):
        return []
    problems = []
    if not re.search(r"season \d{2}", name, re.IGNORECASE):
        problems.append("geen 'Season NN'")
    if not re.search(r"\((?:18|19|20)\d{2}\)", name):
        problems.append("geen jaartal")
    if not re.search(r"tt\d{7,}", name, re.IGNORECASE):
        problems.append("geen IMDb-ID")
    if not re.search(r"tvdbs-\d+", name, re.IGNORECASE):
        problems.append("geen TVDB-seizoen-ID")
    if not problems:
        problems.append("opmaak wijkt af (verwacht 'Serie Season NN (Jaar) [imdbid-tt…] [tvdbs-…]')")
    return problems


def episode_span(season: int, episodes: tuple[int, ...] | list[int]) -> str:
    nums = sorted(episodes)
    if not nums:
        return f"S{season:02d}E00"
    if len(nums) == 1:
        return f"S{season:02d}E{nums[0]:02d}"
    if all(b - a == 1 for a, b in pairwise(nums)):
        return f"S{season:02d}E{nums[0]:02d}-E{nums[-1]:02d}"
    return f"S{season:02d}" + "".join(f"E{n:02d}" for n in nums)  # geen bereik: S01E01E03


def episode_file_name(
    series_title: str, season: int, episodes: tuple[int, ...] | list[int], title: str | None, year: int | None,
    imdb: str | None, tvdb_episode: int | None, ext: str, part: int | None = None, cut: str | None = None,
) -> str:
    name = f"{safe_title(series_title)} - {episode_span(season, episodes)}"
    if title:
        name += f" - {safe_title(title)}"
    if year:
        name += f" - ({year})"
    if imdb:
        name += f" - [imdbid-{imdb}]"
    if tvdb_episode:
        name += f" - [tvdbep-{tvdb_episode}]"
    if part:
        name += f" - pt{part:02d}"
    if cut:
        name += f" - {safe_title(cut)}"
    ext = ext if not ext or ext.startswith(".") else "." + ext
    return name + ext.lower()


_EPISODE_COMPLETE = re.compile(r"^\S.*? - S\d{2}E\d{2}(?:-?E\d{2})*(?: - .+?)? - \((?:18|19|20)\d{2}\) - \[imdbid-tt\d{7,}\] - \[tvdbep-\d+\]")


def episode_name_complete(file_name: str) -> bool:
    """Heeft een afleveringsbestand de volledige opbouw (zonder te controleren of de gegevens kloppen)?"""
    return bool(_EPISODE_COMPLETE.match(file_name))
