"""Doelnamen voor mappen en mediabestanden, en of een huidige naam al volledig is. Puur.

Films en 3D (map én videobestand)::

    Ballerina (2025) [imdbid-tt7181546]
    Ballerina (2025) [imdbid-tt7181546].mkv

Series (hoofdmap)::

    Bones (2005) {imdb-tt0460627}
"""

from __future__ import annotations

import re
import unicodedata

WINDOWS_FORBIDDEN = set('<>:"/\\|?*')

_MOVIE_COMPLETE = re.compile(r"^(?P<title>\S.*?) \((?P<year>(?:18|19|20)\d{2})\) \[imdbid-(?P<imdb>tt\d{7,})\]$")
_SERIES_COMPLETE = re.compile(r"^(?P<title>\S.*?) \((?P<year>(?:18|19|20)\d{2})\) \{imdb-(?P<imdb>tt\d{7,})\}$")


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


def movie_file_name(title: str, year: int | None, imdb: str | None, ext: str) -> str:
    ext = ext if not ext or ext.startswith(".") else "." + ext
    return movie_folder_name(title, year, imdb) + ext.lower()


def series_folder_name(title: str, year: int | None, imdb: str | None) -> str:
    base = _base(title, year)
    return f"{base} {{imdb-{imdb}}}" if imdb else base


def name_problems(name: str, series: bool = False) -> list[str]:
    """Wat er aan een map- of bestandsnaam (zonder extensie) ontbreekt t.o.v. het doelformaat.
    Leeg = volledig (titel, jaartal en IMDb-ID in de juiste opmaak)."""
    pattern = _SERIES_COMPLETE if series else _MOVIE_COMPLETE
    if pattern.match(name):
        return []
    problems = []
    if not re.search(r"\((?:18|19|20)\d{2}\)", name):
        problems.append("geen jaartal")
    if not re.search(r"tt\d{7,}", name, re.IGNORECASE):
        problems.append("geen IMDb-ID")
    if not problems:
        expected = "{imdb-tt…}" if series else "[imdbid-tt…]"
        problems.append(f"opmaak wijkt af (verwacht 'Titel (Jaar) {expected}')")
    return problems
