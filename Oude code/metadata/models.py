"""
Gestandaardiseerd datamodel voor metadata-resultaten.

Elk model bevat:
- Kernvelden (title, year, imdb_id, …)
- Diagnostische velden:
    source          – naam van de provider die het item leverde
    source_id       – native identifier bij die provider
    confidence      – 0–100, betrouwbaarheidsscore
    missing_fields  – lijst van verwachte velden die ontbreken
    conflicts       – lijst van ConflictRecord: veld + twee kandidaat-waarden + reden van keuze
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Any

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Conflict tracking
# ---------------------------------------------------------------------------

@dataclass
class ConflictRecord:
    """Registreert een conflict tussen twee providers voor één veld."""
    field_name: str
    primary_value: Any
    secondary_value: Any
    chosen_value: Any
    reason: str  # waarom de gekozen waarde is geselecteerd


# ---------------------------------------------------------------------------
# Typed metadata modellen
# ---------------------------------------------------------------------------

@dataclass
class EpisodeMeta:
    """Metadata voor één aflevering."""

    # Kernvelden
    episode_number: Optional[int] = None
    season_number: Optional[int] = None
    title: Optional[str] = None
    overview: Optional[str] = None
    airdate: Optional[str] = None          # "YYYY-MM-DD"
    runtime: Optional[int] = None          # minuten
    directors: List[str] = field(default_factory=list)
    writers: List[str] = field(default_factory=list)
    genres: List[str] = field(default_factory=list)
    cast: List[dict] = field(default_factory=list)  # [{"name": ..., "role": ...}]
    imdb_id: Optional[str] = None
    tvdb_episode_id: Optional[int] = None

    # Diagnostisch
    source: Optional[str] = None          # primaire provider
    source_id: Optional[str] = None       # native id bij primaire provider
    confidence: int = 0                   # 0–100
    missing_fields: List[str] = field(default_factory=list)
    conflicts: List[ConflictRecord] = field(default_factory=list)

    def compute_confidence(self) -> int:
        """Bereken en sla de confidence score op op basis van aanwezige velden."""
        weights = {
            "episode_number": 20,
            "title": 20,
            "overview": 15,
            "airdate": 15,
            "runtime": 10,
            "directors": 5,
            "cast": 10,
            "imdb_id": 5,
        }
        score = 0
        missing: List[str] = []
        for f_name, weight in weights.items():
            val = getattr(self, f_name)
            filled = bool(val) if not isinstance(val, list) else bool(val)
            if filled:
                score += weight
            else:
                missing.append(f_name)
        self.confidence = min(score, 100)
        self.missing_fields = missing
        log.debug(
            "EpisodeMeta confidence=%d missing=%s source=%s",
            self.confidence,
            self.missing_fields,
            self.source,
        )
        return self.confidence


@dataclass
class SeasonMeta:
    """Metadata voor één seizoen."""

    season_number: Optional[int] = None
    year: Optional[int] = None
    overview: Optional[str] = None
    tvdb_season_id: Optional[int] = None
    episodes: List[EpisodeMeta] = field(default_factory=list)

    # Diagnostisch
    source: Optional[str] = None
    source_id: Optional[str] = None
    confidence: int = 0
    missing_fields: List[str] = field(default_factory=list)
    conflicts: List[ConflictRecord] = field(default_factory=list)

    def compute_confidence(self) -> int:
        weights = {
            "season_number": 30,
            "year": 20,
            "tvdb_season_id": 20,
            "overview": 10,
            "episodes": 20,
        }
        score = 0
        missing: List[str] = []
        for f_name, weight in weights.items():
            val = getattr(self, f_name)
            filled = val is not None and val != [] and val != ""
            if filled:
                score += weight
            else:
                missing.append(f_name)
        self.confidence = min(score, 100)
        self.missing_fields = missing
        return self.confidence


@dataclass
class SeriesMeta:
    """Metadata voor een serie (root-niveau)."""

    title: Optional[str] = None
    year: Optional[int] = None
    overview: Optional[str] = None
    imdb_id: Optional[str] = None
    tvdb_series_id: Optional[int] = None
    tmdb_id: Optional[int] = None          # TMDb series-ID
    genres: List[str] = field(default_factory=list)
    cast: List[dict] = field(default_factory=list)
    seasons: List[SeasonMeta] = field(default_factory=list)

    # Diagnostisch
    source: Optional[str] = None
    source_id: Optional[str] = None
    confidence: int = 0
    missing_fields: List[str] = field(default_factory=list)
    conflicts: List[ConflictRecord] = field(default_factory=list)

    def compute_confidence(self) -> int:
        weights = {
            "title": 25,
            "year": 15,
            "imdb_id": 20,
            "tvdb_series_id": 10,
            "tmdb_id": 10,
            "overview": 10,
            "genres": 5,
            "cast": 5,
        }
        score = 0
        missing: List[str] = []
        for f_name, weight in weights.items():
            val = getattr(self, f_name)
            filled = val is not None and val != [] and val != ""
            if filled:
                score += weight
            else:
                missing.append(f_name)
        self.confidence = min(score, 100)
        self.missing_fields = missing
        return self.confidence


@dataclass
class MovieMeta:
    """Metadata voor een film."""

    title: Optional[str] = None
    year: Optional[int] = None
    overview: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None          # TMDb film-ID
    runtime: Optional[int] = None          # minuten
    genres: List[str] = field(default_factory=list)
    directors: List[str] = field(default_factory=list)
    writers: List[str] = field(default_factory=list)
    cast: List[dict] = field(default_factory=list)
    rating: Optional[float] = None         # IMDb/TMDb-score 0.0–10.0
    votes: Optional[int] = None

    # Diagnostisch
    source: Optional[str] = None
    source_id: Optional[str] = None
    confidence: int = 0
    missing_fields: List[str] = field(default_factory=list)
    conflicts: List[ConflictRecord] = field(default_factory=list)

    def compute_confidence(self) -> int:
        weights = {
            "title": 25,
            "year": 15,
            "imdb_id": 15,
            "tmdb_id": 5,
            "overview": 15,
            "runtime": 5,
            "genres": 5,
            "directors": 5,
            "cast": 5,
            "rating": 5,
        }
        score = 0
        missing: List[str] = []
        for f_name, weight in weights.items():
            val = getattr(self, f_name)
            filled = val is not None and val != [] and val != ""
            if filled:
                score += weight
            else:
                missing.append(f_name)
        self.confidence = min(score, 100)
        self.missing_fields = missing
        log.debug(
            "MovieMeta confidence=%d missing=%s source=%s",
            self.confidence,
            self.missing_fields,
            self.source,
        )
        return self.confidence
