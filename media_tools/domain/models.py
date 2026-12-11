"""Domeinmodellen voor metadata-opvragingen.

Deze module bevat alleen pure datatypes: geen netwerk, geen bestandssysteem en geen Qt.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, TypeVar

T = TypeVar("T")

_IMDB_RE = re.compile(r"^tt\d{7,10}$")


class MediaKind(str, Enum):
    MOVIE = "movie"
    SERIES = "series"


class ProviderName(str, Enum):
    TMDB = "tmdb"
    OMDB = "omdb"
    TVDB = "tvdb"
    TVMAZE = "tvmaze"


class SeasonOrder(str, Enum):
    """Seizoensvolgorde zoals de gebruiker die kiest (TVDB-terminologie)."""

    OFFICIAL = "official"
    DVD = "dvd"
    ABSOLUTE = "absolute"


class LookupStatus(str, Enum):
    """Expliciete uitkomst van een opvraging. Elke status heeft een eigen betekenis."""

    FOUND = "found"
    NOT_FOUND = "not_found"
    NOT_CONFIGURED = "not_configured"  # sleutel ontbreekt: geen netwerkcall gedaan
    AUTH_FAILED = "auth_failed"  # sleutel geweigerd door de provider
    RATE_LIMITED = "rate_limited"  # limiet bereikt, ook na wachten
    UNAVAILABLE = "unavailable"  # netwerkfout, timeout of 5xx na retries
    INVALID_INPUT = "invalid_input"  # ongeldige invoer, er is niets opgevraagd
    INVALID_RESPONSE = "invalid_response"  # provider gaf onverwachte data terug
    UNSUPPORTED = "unsupported"  # deze provider kan deze vraag niet beantwoorden
    CANCELLED = "cancelled"


def normalize_imdb_id(value: str | None) -> str | None:
    """Geef een genormaliseerd IMDb-ID (``tt1234567``) terug, of ``None`` als het ongeldig is."""
    if value is None:
        return None
    candidate = value.strip().lower()
    if candidate.isdigit():
        candidate = "tt" + candidate.zfill(7)
    return candidate if _IMDB_RE.match(candidate) else None


@dataclass(frozen=True)
class ProviderIds:
    imdb: str | None = None
    tmdb: int | None = None
    tvdb: int | None = None
    tvmaze: int | None = None

    def is_empty(self) -> bool:
        return self.imdb is None and self.tmdb is None and self.tvdb is None and self.tvmaze is None


@dataclass(frozen=True)
class Candidate:
    """Eén zoekresultaat van één provider."""

    provider: ProviderName
    kind: MediaKind
    title: str
    year: int | None
    ids: ProviderIds
    overview: str | None = None
    original_title: str | None = None


@dataclass(frozen=True)
class MovieRecord:
    provider: ProviderName
    title: str
    year: int | None
    ids: ProviderIds
    overview: str | None = None
    runtime_minutes: int | None = None
    genres: tuple[str, ...] = ()
    rating: float | None = None
    votes: int | None = None
    original_title: str | None = None


@dataclass(frozen=True)
class SeasonRecord:
    provider: ProviderName
    number: int
    order: SeasonOrder
    provider_season_id: int | None = None
    name: str | None = None
    year: int | None = None
    episode_count: int | None = None


@dataclass(frozen=True)
class SeriesRecord:
    provider: ProviderName
    title: str
    year: int | None
    ids: ProviderIds
    overview: str | None = None
    genres: tuple[str, ...] = ()
    rating: float | None = None
    votes: int | None = None
    season_count: int | None = None
    original_title: str | None = None


@dataclass(frozen=True)
class EpisodeRecord:
    provider: ProviderName
    season: int
    number: int
    title: str | None
    aired: str | None = None  # ISO-datum JJJJ-MM-DD
    overview: str | None = None
    runtime_minutes: int | None = None
    provider_episode_id: int | None = None
    imdb: str | None = None
    rating: float | None = None
    language: str | None = None  # taal van ``title`` (ISO 639-1), als de provider die opgeeft
    # signalen om echte specials (seizoen 0) van extra's te onderscheiden
    airs_before_season: int | None = None  # TVDB: special hoort vóór dit seizoen ...
    airs_before_episode: int | None = None  # ... en vóór deze aflevering
    airs_after_season: int | None = None  # TVDB: special hoort na dit seizoen
    is_movie: bool | None = None  # TVDB
    special_type: str | None = None  # TVMaze: significant_special / insignificant_special


@dataclass(frozen=True)
class LookupResult(Generic[T]):
    """Resultaat van één opvraging bij één provider."""

    provider: ProviderName
    status: LookupStatus
    value: T | None = None
    message: str = ""
    attempts: int = 0  # totaal aantal HTTP-verzoeken voor deze opvraging
    retries: int = 0  # waarvan herhaalde pogingen na een tijdelijke fout

    @property
    def ok(self) -> bool:
        return self.status is LookupStatus.FOUND


@dataclass
class CancelToken:
    """Thread-veilige annuleervlag die lopende opvragingen (en wachttijden) onderbreekt."""

    _event: threading.Event = field(default_factory=threading.Event)

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, seconds: float) -> bool:
        """Wacht maximaal ``seconds``; geeft ``True`` terug als er intussen is geannuleerd."""
        return self._event.wait(max(0.0, seconds))


def parse_year(value: object) -> int | None:
    """Haal een jaartal uit waarden zoals ``1999``, ``"1999-03-31"`` of ``"2008–2013"``."""
    if value is None:
        return None
    match = re.match(r"\s*(\d{4})", str(value))
    if not match:
        return None
    year = int(match.group(1))
    return year if 1870 <= year <= 2200 else None
