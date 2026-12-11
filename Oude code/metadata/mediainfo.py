"""
MEDIAINFO module: Metadata resolution for top-level media directories.

Determines whether a directory contains a movie or series and retrieves/verifies
its IMDb ID using the configured credentials (OMDb, TVDB, TMDB).

Formats directory names as: NAME (YEAR) {imdb-ttNNNNNNN}

Usage:

    from metadata.mediainfo import MediaInfoResolver
    from metadata.cache import TTLCache
    from metadata.orchestrator import MetadataOrchestrator

    resolver = MediaInfoResolver(
        orchestrator=...,      # MetadataOrchestrator instance
        cache=...,             # TTLCache (optional)
    )

    # Resolve a movie or series from directory path
    result = resolver.resolve_media(
        directory_path="\\\\nas\\Films\\The Inception",
        title_hint="The Inception",
        year_hint=2010,
        media_type=None,       # auto-detect: "movie" or "series"
    )

    if result.success:
        formatted_name = result.formatted_name
        imdb_id = result.imdb_id
    else:
        print(f"Resolution failed: {result.error_message}")
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from metadata.models import ConflictRecord, MovieMeta, SeriesMeta

log = logging.getLogger(__name__)


# ============================================================================
# Data Models
# ============================================================================

@dataclass
class MediaInfoResult:
    """Result of a media resolution attempt."""

    success: bool
    media_type: Optional[str] = None  # "movie" or "series"
    title: Optional[str] = None
    year: Optional[int] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    formatted_name: Optional[str] = None
    confidence: int = 0
    source: Optional[str] = None  # which provider gave the best result
    error_message: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    metadata_model: Optional[Any] = None  # MovieMeta or SeriesMeta for reference


# ============================================================================
# MediaInfoResolver
# ============================================================================

class MediaInfoResolver:
    """
    Top-level media resolver: determines if a directory contains a movie or series,
    looks up its metadata via configured providers, and returns a formatted directory
    name with verified IMDb ID.

    Thread-safe caching is handled by an optional external TTLCache.
    """

    def __init__(
        self,
        orchestrator: Any,     # MetadataOrchestrator
        cache: Any = None,     # TTLCache (optional)
    ):
        """
        Initialize MediaInfoResolver.

        Parameters
        ----------
        orchestrator:
            MetadataOrchestrator instance providing access to TMDb, OMDb, TVDB.
        cache:
            Optional TTLCache for caching resolved media. Keys are formatted
            as "mediainfo:{media_type}:{title}:{year}".
        """
        self.orchestrator = orchestrator
        self.cache = cache

    def resolve_media(
        self,
        directory_path: str,
        title_hint: Optional[str] = None,
        year_hint: Optional[int] = None,
        media_type: Optional[str] = None,
    ) -> MediaInfoResult:
        """
        Resolve top-level media metadata from a directory path.

        Attempts to determine if the media is a movie or series, looks up metadata
        via configured providers, and returns formatted directory name with IMDb ID.

        Parameters
        ----------
        directory_path:
            Full path to the top-level media directory.
        title_hint:
            Optional title hint (e.g., from directory name). If not provided,
            attempts to extract from directory basename.
        year_hint:
            Optional year hint for disambiguation. If not provided, attempts
            to extract from directory basename or provider data.
        media_type:
            Optional media type ("movie" or "series"). If None, attempts
            auto-detection based on directory contents or naming patterns.

        Returns
        -------
        MediaInfoResult
            Contains success status, extracted/verified metadata, formatted name,
            and any warnings or errors encountered.
        """
        try:
            # Step 1: Extract title/year hints from directory if not provided
            if not title_hint:
                title_hint = self._extract_title_from_path(directory_path)
            if not year_hint:
                year_hint = self._extract_year_from_path(directory_path)

            if not title_hint:
                return MediaInfoResult(
                    success=False,
                    error_message="Could not extract title from directory path.",
                )

            # Step 2: Determine media type if not specified
            if not media_type:
                media_type = self._detect_media_type(directory_path, title_hint, year_hint)

            # Step 3: Try cache first
            cache_key = self._make_cache_key(media_type, title_hint, year_hint)
            if self.cache:
                cached = self.cache.get(cache_key)
                if cached:
                    log.debug("Cache hit for %s", cache_key)
                    return cached

            # Step 4: Look up metadata based on type
            if media_type == "movie":
                result = self._resolve_movie(title_hint, year_hint)
            elif media_type == "series":
                result = self._resolve_series(title_hint, year_hint)
            else:
                return MediaInfoResult(
                    success=False,
                    error_message=f"Unknown media type: {media_type}",
                )

            # Step 5: Cache and return
            if self.cache and result.success:
                self.cache.set(cache_key, result)

            return result

        except Exception as e:
            log.exception("Unhandled exception in resolve_media")
            return MediaInfoResult(
                success=False,
                error_message=f"Unhandled exception: {str(e)}",
            )

    def _resolve_movie(
        self,
        title: str,
        year: Optional[int] = None,
    ) -> MediaInfoResult:
        """
        Resolve a movie's metadata via the orchestrator.

        Parameters
        ----------
        title:
            Movie title.
        year:
            Optional release year for disambiguation.

        Returns
        -------
        MediaInfoResult
            Populated with movie metadata and formatted name.
        """
        try:
            movie: MovieMeta = self.orchestrator.lookup_movie(title, year_hint=year)

            if not movie or not movie.imdb_id:
                return MediaInfoResult(
                    success=False,
                    media_type="movie",
                    title=title,
                    year=year,
                    error_message=f"No movie found for '{title}' ({year or '?'})",
                )

            # Compute confidence and extract verified fields
            movie.compute_confidence()

            formatted_name = self._format_media_name(movie.title, movie.year, movie.imdb_id)

            return MediaInfoResult(
                success=True,
                media_type="movie",
                title=movie.title,
                year=movie.year,
                imdb_id=movie.imdb_id,
                tmdb_id=movie.tmdb_id,
                formatted_name=formatted_name,
                confidence=movie.confidence,
                source=movie.source,
                metadata_model=movie,
            )

        except Exception as e:
            log.exception("Error resolving movie")
            return MediaInfoResult(
                success=False,
                media_type="movie",
                title=title,
                year=year,
                error_message=f"Error looking up movie: {str(e)}",
            )

    def _resolve_series(
        self,
        title: str,
        year: Optional[int] = None,
    ) -> MediaInfoResult:
        """
        Resolve a series's metadata via the orchestrator.

        Parameters
        ----------
        title:
            Series title.
        year:
            Optional start year for disambiguation.

        Returns
        -------
        MediaInfoResult
            Populated with series metadata and formatted name.
        """
        try:
            series: SeriesMeta = self.orchestrator.lookup_series(title, year_hint=year)

            if not series or not series.imdb_id:
                return MediaInfoResult(
                    success=False,
                    media_type="series",
                    title=title,
                    year=year,
                    error_message=f"No series found for '{title}' ({year or '?'})",
                )

            # Compute confidence and extract verified fields
            series.compute_confidence()

            formatted_name = self._format_media_name(series.title, series.year, series.imdb_id)

            return MediaInfoResult(
                success=True,
                media_type="series",
                title=series.title,
                year=series.year,
                imdb_id=series.imdb_id,
                tmdb_id=series.tmdb_id,
                tvdb_id=series.tvdb_series_id,
                formatted_name=formatted_name,
                confidence=series.confidence,
                source=series.source,
                metadata_model=series,
            )

        except Exception as e:
            log.exception("Error resolving series")
            return MediaInfoResult(
                success=False,
                media_type="series",
                title=title,
                year=year,
                error_message=f"Error looking up series: {str(e)}",
            )

    def _detect_media_type(
        self,
        directory_path: str,
        title_hint: str,
        year_hint: Optional[int] = None,
    ) -> Optional[str]:
        """
        Attempt to auto-detect media type (movie vs series).

        Heuristics:
        1. Try to look up as series first (TV series are more structured in TVDB/TMDb).
        2. If series lookup fails, try movie.
        3. If both fail, return None.

        Parameters
        ----------
        directory_path:
            Full path to media directory.
        title_hint:
            Extracted or provided title.
        year_hint:
            Extracted or provided year.

        Returns
        -------
        "movie", "series", or None
        """
        try:
            # Try series first
            series = self.orchestrator.lookup_series(title_hint, year_hint=year_hint)
            if series and series.imdb_id:
                log.debug("Auto-detected as series: %s", title_hint)
                return "series"
        except Exception as e:
            log.debug("Series lookup failed during detection: %s", str(e))

        try:
            # Try movie
            movie = self.orchestrator.lookup_movie(title_hint, year_hint=year_hint)
            if movie and movie.imdb_id:
                log.debug("Auto-detected as movie: %s", title_hint)
                return "movie"
        except Exception as e:
            log.debug("Movie lookup failed during detection: %s", str(e))

        log.warning("Could not auto-detect media type for %s", title_hint)
        return None

    @staticmethod
    def _extract_title_from_path(directory_path: str) -> Optional[str]:
        """
        Extract title from directory basename.

        Handles common patterns:
        - "Title (Year)" -> "Title"
        - "Title (Year) {imdb-ttNNNNNNN}" -> "Title"
        - "Title - Year" -> "Title"

        Parameters
        ----------
        directory_path:
            Full path to directory.

        Returns
        -------
        Extracted title or None.
        """
        basename = os.path.basename(directory_path.rstrip(os.sep))
        if not basename:
            return None

        # Remove IMDb tag if present
        basename = re.sub(r'\{imdb-tt\d+\}', '', basename, flags=re.IGNORECASE).strip()

        # Remove year patterns: (YYYY), -YYYY
        basename = re.sub(r'\s*\(\d{4}\)\s*', '', basename).strip()
        basename = re.sub(r'\s*-\s*\d{4}\s*$', '', basename).strip()

        return basename if basename else None

    @staticmethod
    def _extract_year_from_path(directory_path: str) -> Optional[int]:
        """
        Extract 4-digit year from directory basename.

        Looks for patterns:
        - (YYYY)
        - -YYYY at end
        - YYYY in IMDb tag context

        Parameters
        ----------
        directory_path:
            Full path to directory.

        Returns
        -------
        Extracted year or None.
        """
        basename = os.path.basename(directory_path.rstrip(os.sep))
        if not basename:
            return None

        # Look for (YYYY)
        match = re.search(r'\((\d{4})\)', basename)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                pass

        # Look for -YYYY at end
        match = re.search(r'-(\d{4})\s*$', basename)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                pass

        return None

    @staticmethod
    def _format_media_name(
        title: Optional[str],
        year: Optional[int],
        imdb_id: Optional[str],
    ) -> str:
        """
        Format media directory name as: TITLE (YEAR) {imdb-ttNNNNNNN}

        Parameters
        ----------
        title:
            Media title.
        year:
            Release/start year.
        imdb_id:
            IMDb identifier (should be lowercase "ttNNNNNNN").

        Returns
        -------
        Formatted name.
        """
        if not title:
            title = "Unknown"

        parts = [title.strip()]

        if year:
            parts.append(f"({year})")

        if imdb_id:
            # Ensure IMDb ID is lowercase and in correct format
            imdb_id_normalized = imdb_id.lower()
            if not imdb_id_normalized.startswith("tt"):
                imdb_id_normalized = f"tt{imdb_id_normalized}"
            formatted_name = " ".join(parts)
            formatted_name += f" {{imdb-{imdb_id_normalized}}}"
            return formatted_name

        return " ".join(parts)

    @staticmethod
    def _make_cache_key(
        media_type: Optional[str],
        title: str,
        year: Optional[int] = None,
    ) -> str:
        """
        Create a cache key for media resolution results.

        Parameters
        ----------
        media_type:
            "movie" or "series".
        title:
            Media title.
        year:
            Optional year.

        Returns
        -------
        Cache key string.
        """
        year_str = str(year) if year else "?"
        return f"mediainfo:{media_type}:{title}:{year_str}".lower()
