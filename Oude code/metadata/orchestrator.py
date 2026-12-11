"""
Centrale metadata-orchestrator.

Bepaalt de lookupstrategie per media-type en coördineert de aanroepen
naar de afzonderlijke providers (TMDb, OMDb, TVDB).

Bronstrategie:
- Films:    TMDb primair → OMDb secundair/fallback → IMDb-pad alleen noodpad.
- Series:   TMDb en/of TVDB primair voor structuur; OMDb secundair voor verrijking.
- Episodes: TMDb en/of TVDB primair (nummering / title / airdate); OMDb secundair.

Confidence scoring:
- Elk resultaat-model krijgt een score (0–100) op basis van de aanwezige velden.
- Conflicten (zelfde veld, andere waarde) worden vastgelegd in het model.

Caching:
- Resultaten worden op hoog niveau gecached in een TTLCache.
- Negatieve resultaten (niet gevonden) worden ook gecached (kortere TTL).

Gebruik::

    from metadata.orchestrator import MetadataOrchestrator

    orch = MetadataOrchestrator(
        tmdb_provider=...,   # TMDbProvider  (primair voor films en series)
        omdb_provider=...,   # OMDbProvider  (secundair/fallback)
        tvdb_provider=...,   # TVDBProvider  (primair voor afleveringsstructuur)
        cache=...,           # TTLCache  (optioneel)
    )

    movie  = orch.lookup_movie("Inception", year_hint=2010)
    series = orch.lookup_series("Breaking Bad", year_hint=2008)
    episodes = orch.lookup_episodes(
        tvdb_season_id=...,
        season_number=1,
    )
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from metadata.models import (
    ConflictRecord,
    EpisodeMeta,
    MovieMeta,
    SeasonMeta,
    SeriesMeta,
)
from metadata.title_utils import title_search_variants

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Prioriteitsregels per veld
# ---------------------------------------------------------------------------
# Hogere waarde = hogere prioriteit (primaire bron wint bij gelijke prioriteit)
#
# Films: TMDb is primair (rijke structuurdata), OMDb secundair (IMDb-rating verrijking).
# Series/Episodes: TMDb en TVDB zijn primair; OMDb verrijkt.

_MOVIE_FIELD_PRIORITY: Dict[str, Dict[str, int]] = {
    "title":     {"tmdb": 12, "omdb": 10, "tvdb": 5},
    "year":      {"tmdb": 12, "omdb": 10, "tvdb": 5},
    "overview":  {"tmdb": 12, "omdb": 10, "tvdb": 3},
    "runtime":   {"tmdb": 10, "omdb": 10, "tvdb": 3},
    "genres":    {"tmdb": 10, "omdb": 8,  "tvdb": 5},
    "directors": {"tmdb": 10, "omdb": 8,  "tvdb": 5},
    "writers":   {"tmdb": 10, "omdb": 8,  "tvdb": 5},
    "cast":      {"tmdb": 10, "omdb": 7,  "tvdb": 7},
    "rating":    {"omdb": 10, "tmdb": 8,  "tvdb": 0},
    "votes":     {"omdb": 10, "tmdb": 8,  "tvdb": 0},
    "imdb_id":   {"omdb": 10, "tmdb": 9,  "tvdb": 5},
}

_SERIES_FIELD_PRIORITY: Dict[str, Dict[str, int]] = {
    "title":          {"tvdb": 10, "tmdb": 10, "omdb": 5},
    "year":           {"tmdb": 10, "tvdb": 8,  "omdb": 5},
    "overview":       {"tmdb": 10, "tvdb": 7,  "omdb": 8},
    "genres":         {"tmdb": 8,  "tvdb": 5,  "omdb": 8},
    "cast":           {"tmdb": 10, "tvdb": 8,  "omdb": 5},
    "imdb_id":        {"omdb": 10, "tmdb": 9,  "tvdb": 5},
    "tvdb_series_id": {"tvdb": 10, "tmdb": 0,  "omdb": 0},
    "tmdb_id":        {"tmdb": 10, "tvdb": 0,  "omdb": 0},
}

_EPISODE_FIELD_PRIORITY: Dict[str, Dict[str, int]] = {
    "title":          {"tvdb": 10, "tmdb": 10, "omdb": 3},
    "overview":       {"tmdb": 9,  "tvdb": 8,  "omdb": 7},
    "airdate":        {"tvdb": 10, "tmdb": 10, "omdb": 5},
    "runtime":        {"tmdb": 8,  "tvdb": 7,  "omdb": 8},
    "directors":      {"tvdb": 8,  "tmdb": 8,  "omdb": 5},
    "writers":        {"tvdb": 8,  "tmdb": 8,  "omdb": 5},
    "genres":         {"tvdb": 5,  "tmdb": 5,  "omdb": 8},
    "cast":           {"tmdb": 10, "tvdb": 9,  "omdb": 4},
    "imdb_id":        {"omdb": 10, "tvdb": 0,  "tmdb": 5},
    "tvdb_episode_id":{"tvdb": 10, "tmdb": 0,  "omdb": 0},
}

_DEFAULT_SEASON_TYPE_FALLBACKS: Dict[str, List[str]] = {
    "official": ["official", "episodic", "aired", "dvd", "absolute"],
    "episodic": ["episodic", "official", "aired", "dvd", "absolute"],
    "aired": ["aired", "official", "episodic", "dvd", "absolute"],
    "dvd": ["dvd", "official", "episodic", "aired", "absolute"],
    "absolute": ["absolute", "official", "episodic", "aired", "dvd"],
}


def _season_types_to_try(preferred: str) -> List[str]:
    base = (preferred or "official").strip().lower()
    ordered = _DEFAULT_SEASON_TYPE_FALLBACKS.get(base, [base, "official", "episodic", "aired", "dvd", "absolute"])
    result: List[str] = []
    for ent in ordered:
        slug = (ent or "").strip().lower()
        if slug and slug not in result:
            result.append(slug)
    if not result:
        return ["official", "episodic", "aired", "dvd", "absolute"]
    return result


# ---------------------------------------------------------------------------
# MetadataOrchestrator
# ---------------------------------------------------------------------------

class MetadataOrchestrator:
    """
    Coördineert metadata-lookups over meerdere providers.

    Parameters
    ----------
    tmdb_provider:
        TMDbProvider-instantie (of compatible mock).  Primaire bron voor
        films en series.  Mag *None* zijn wanneer TMDb niet geconfigureerd is.
    omdb_provider:
        OMDbProvider-instantie (of compatible mock).  Secundaire/fallback bron.
    tvdb_provider:
        TVDBProvider-instantie (of compatible mock).  Primaire bron voor
        afleveringsstructuur/nummering.  Mag *None* zijn.
    cache:
        Optionele TTLCache voor gecombineerde resultaten op hoog niveau.
    """

    def __init__(
        self,
        omdb_provider: Any = None,   # OMDbProvider
        tvdb_provider: Any = None,   # TVDBProvider
        cache: Any = None,           # TTLCache
        tmdb_provider: Any = None,   # TMDbProvider  (primair)
    ):
        self._omdb = omdb_provider
        self._tvdb = tvdb_provider
        self._tmdb = tmdb_provider
        self._cache = cache

    # ------------------------------------------------------------------
    # Films
    # ------------------------------------------------------------------

    def lookup_movie(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> MovieMeta:
        """
        Haal filmmetadata op.

        Strategie: TMDb primair → OMDb secundair/fallback.
        """
        cache_key = f"orch:movie:{title.lower()}:{year_hint}:{imdb_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                log.debug("Orchestrator: negatief gecached film title=%r", title)
                return MovieMeta()
            cached = self._cache.get(cache_key)
            if cached is not None:
                log.debug("Orchestrator: cache-hit film title=%r", title)
                return cached  # type: ignore[return-value]

        log.info("Orchestrator: film-lookup title=%r year=%s imdb_id=%r", title, year_hint, imdb_id)

        # Stap 1 – TMDb (primair)
        tmdb_data = None
        if self._tmdb is not None:
            try:
                tmdb_data = self._tmdb.fetch_movie(title, year_hint=year_hint, imdb_id=imdb_id)
                log.debug("Orchestrator: TMDb film-data title=%r -> %r", title, tmdb_data and tmdb_data.get("title"))
            except Exception as exc:
                log.warning("Orchestrator: TMDb film-fout: %s", exc)

        # Stap 2 – OMDb (secundair / fallback)
        # Geef imdb_id mee: OMDb kan dan direct via ?i=<id> ophalen, wat
        # betrouwbaarder is dan titelzoeking bij accenten/speciale tekens.
        omdb_data = None
        if self._omdb is not None:
            try:
                omdb_data = self._omdb.fetch_movie(title, year_hint=year_hint, imdb_id=imdb_id)
                log.debug("Orchestrator: OMDb film-data title=%r -> %r", title, omdb_data and omdb_data.get("title"))
            except Exception as exc:
                log.warning("Orchestrator: OMDb film-fout: %s", exc)

        # Stap 3 – Accent-fallback: probeer ASCII-titelvarianten als beide
        # providers niets teruggeven en er geen imdb_id beschikbaar is.
        if not tmdb_data and not omdb_data and imdb_id is None:
            variants = title_search_variants(title)
            for variant in variants[1:]:   # variants[0] is de originele titel
                log.debug("Orchestrator: accent-fallback variant=%r", variant)
                if self._tmdb is not None and tmdb_data is None:
                    try:
                        tmdb_data = self._tmdb.fetch_movie(variant, year_hint=year_hint)
                        if tmdb_data:
                            log.info("Orchestrator: TMDb treffer via variant=%r", variant)
                    except Exception as exc:
                        log.warning("Orchestrator: TMDb accent-fallback fout: %s", exc)
                if self._omdb is not None and omdb_data is None:
                    try:
                        omdb_data = self._omdb.fetch_movie(variant, year_hint=year_hint)
                        if omdb_data:
                            log.info("Orchestrator: OMDb treffer via variant=%r", variant)
                    except Exception as exc:
                        log.warning("Orchestrator: OMDb accent-fallback fout: %s", exc)
                if tmdb_data or omdb_data:
                    break

        movie = self._build_movie_meta(tmdb_data=tmdb_data, omdb_data=omdb_data)

        if movie.title:
            log.info(
                "Orchestrator: film gevonden title=%r imdb_id=%r confidence=%d",
                movie.title,
                movie.imdb_id,
                movie.confidence,
            )
            if self._cache is not None:
                self._cache.set(cache_key, movie)
        else:
            log.info("Orchestrator: film NIET gevonden title=%r", title)
            if self._cache is not None:
                self._cache.set_negative(cache_key)

        return movie

    def search_movies(self, title: str) -> List[Dict[str, Any]]:
        """Zoek films (geeft een lijst van kandidaten terug). TMDb primair, OMDb fallback."""
        # TMDb primair
        if self._tmdb is not None:
            try:
                results = self._tmdb.search_movies(title) or []
                if results:
                    return results
            except Exception as exc:
                log.warning("Orchestrator: TMDb film-search fout: %s", exc)
        # OMDb fallback
        if self._omdb is None:
            return []
        try:
            return self._omdb.search_movies(title) or []
        except Exception as exc:
            log.warning("Orchestrator: OMDb film-search fout: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Series
    # ------------------------------------------------------------------

    def lookup_series(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> SeriesMeta:
        """
        Haal serie-metadata op.

        Strategie: TMDb en TVDB co-primair voor structuur; OMDb secundair
        voor aanvullende velden (overview, genres, rating).
        """
        cache_key = f"orch:series:{title.lower()}:{year_hint}:{imdb_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                log.debug("Orchestrator: negatief gecached serie title=%r", title)
                return SeriesMeta()
            cached = self._cache.get(cache_key)
            if cached is not None:
                log.debug("Orchestrator: cache-hit serie title=%r", title)
                return cached  # type: ignore[return-value]

        log.info("Orchestrator: serie-lookup title=%r year=%s imdb_id=%r", title, year_hint, imdb_id)

        # Stap 1 – TMDb (co-primair voor serie-metadata)
        tmdb_data = None
        tmdb_series_id: Optional[int] = None
        resolved_imdb_id = imdb_id
        if self._tmdb is not None:
            try:
                tmdb_data = self._tmdb.fetch_series(title, year_hint=year_hint, imdb_id=imdb_id)
                if tmdb_data:
                    tmdb_series_id = tmdb_data.get("tmdb_id")
                    if not resolved_imdb_id:
                        resolved_imdb_id = tmdb_data.get("imdb_id")
                    log.debug("Orchestrator: TMDb serie-data title=%r tmdb_id=%s", title, tmdb_series_id)
            except Exception as exc:
                log.warning("Orchestrator: TMDb serie-fout: %s", exc)

        # Stap 2 – TVDB (co-primair voor afleveringsstructuur/nummering)
        tvdb_series_id: Optional[int] = None
        if self._tvdb is not None and resolved_imdb_id:
            try:
                tvdb_series_id = self._tvdb.find_series_id_by_imdb(resolved_imdb_id)
                log.debug("Orchestrator: TVDB series_id=%s voor imdb_id=%r", tvdb_series_id, resolved_imdb_id)
            except Exception as exc:
                log.warning("Orchestrator: TVDB series-lookup (imdb) fout: %s", exc)

        # Stap 2b – TVDB titelgebaseerde fallback (als geen imdb_id of imdb-lookup mislukte)
        if self._tvdb is not None and tvdb_series_id is None:
            for variant in title_search_variants(title):
                try:
                    finder = getattr(self._tvdb, "find_series_id_by_name_advanced", None)
                    if callable(finder):
                        sid_candidate = finder(
                            variant,
                            year_hint=year_hint,
                            imdb_id=resolved_imdb_id,
                        )
                        if isinstance(sid_candidate, int):
                            tvdb_series_id = sid_candidate
                        else:
                            tvdb_series_id = self._tvdb.find_series_id_by_name(variant)
                    else:
                        tvdb_series_id = self._tvdb.find_series_id_by_name(variant)
                    if tvdb_series_id:
                        log.info(
                            "Orchestrator: TVDB series_id=%s gevonden via titel-variant=%r",
                            tvdb_series_id,
                            variant,
                        )
                        break
                except Exception as exc:
                    log.warning("Orchestrator: TVDB titelzoekopdracht fout variant=%r: %s", variant, exc)

        # Stap 3 – OMDb (secundair / verrijking)
        omdb_data = None
        if self._omdb is not None:
            try:
                omdb_data = self._omdb.fetch_series(
                    title,
                    year_hint=year_hint,
                    imdb_id=resolved_imdb_id,
                )
                if not resolved_imdb_id and omdb_data:
                    resolved_imdb_id = omdb_data.get("imdb_id")
                log.debug("Orchestrator: OMDb serie-data title=%r -> %r", title, omdb_data and omdb_data.get("title"))
            except Exception as exc:
                log.warning("Orchestrator: OMDb serie-fout: %s", exc)

        # Stap 4 – Accent-fallback: probeer alternatieve titelvarianten als TMDb en OMDb
        # niets teruggeven (bijv. diakritische tekens of alternatieve notaties).
        if not tmdb_data and not omdb_data:
            for variant in title_search_variants(title)[1:]:
                log.debug("Orchestrator: serie accent-fallback variant=%r", variant)
                if self._tmdb is not None and tmdb_data is None:
                    try:
                        tmdb_data = self._tmdb.fetch_series(variant, year_hint=year_hint)
                        if tmdb_data:
                            tmdb_series_id = tmdb_data.get("tmdb_id")
                            log.info("Orchestrator: TMDb serie-treffer via variant=%r", variant)
                    except Exception as exc:
                        log.warning("Orchestrator: TMDb serie accent-fallback fout: %s", exc)
                if self._omdb is not None and omdb_data is None:
                    try:
                        omdb_data = self._omdb.fetch_series(
                            variant,
                            year_hint=year_hint,
                            imdb_id=resolved_imdb_id,
                        )
                        if omdb_data:
                            if not resolved_imdb_id:
                                resolved_imdb_id = omdb_data.get("imdb_id")
                            log.info("Orchestrator: OMDb serie-treffer via variant=%r", variant)
                    except Exception as exc:
                        log.warning("Orchestrator: OMDb serie accent-fallback fout: %s", exc)
                if tmdb_data or omdb_data:
                    break

        # Geen echte provider-data beschikbaar → leeg model teruggeven
        has_any_data = bool(tmdb_data or tvdb_series_id or omdb_data)
        if not has_any_data:
            log.info("Orchestrator: serie NIET gevonden title=%r (geen provider-data)", title)
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return SeriesMeta()

        series = self._build_series_meta(
            tmdb_data=tmdb_data,
            tmdb_series_id=tmdb_series_id,
            tvdb_series_id=tvdb_series_id,
            tvdb_title=title,
            tvdb_year=year_hint,
            omdb_data=omdb_data,
            imdb_id=resolved_imdb_id,
        )

        if series.title:
            log.info(
                "Orchestrator: serie gevonden title=%r imdb_id=%r tvdb_id=%r tmdb_id=%r confidence=%d",
                series.title,
                series.imdb_id,
                series.tvdb_series_id,
                series.tmdb_id,
                series.confidence,
            )
            if self._cache is not None:
                self._cache.set(cache_key, series)
        else:
            log.info("Orchestrator: serie NIET gevonden title=%r", title)
            if self._cache is not None:
                self._cache.set_negative(cache_key)

        return series

    def search_series(self, title: str) -> List[Dict[str, Any]]:
        """Zoek series (geeft een lijst van kandidaten terug). TMDb primair, OMDb fallback."""
        # TMDb primair
        if self._tmdb is not None:
            try:
                results = self._tmdb.search_series(title) or []
                if results:
                    return results
            except Exception as exc:
                log.warning("Orchestrator: TMDb serie-search fout: %s", exc)
        # OMDb fallback
        if self._omdb is None:
            return []
        try:
            return self._omdb.search_series(title) or []
        except Exception as exc:
            log.warning("Orchestrator: OMDb serie-search fout: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Seizoenen
    # ------------------------------------------------------------------

    def lookup_seasons_map(
        self,
        tvdb_series_id: int,
        season_type: str = "official",
    ) -> Dict[int, int]:
        """
        Geef {seizoen_nummer: tvdb_seizoen_id} terug.
        """
        if self._tvdb is None:
            return {}
        try:
            return self._tvdb.fetch_seasons_map(tvdb_series_id, season_type=season_type)
        except Exception as exc:
            log.warning("Orchestrator: TVDB seasons_map fout: %s", exc)
            return {}

    def resolve_series_season_context(
        self,
        title: str,
        season_number: int,
        preferred_season_type: str = "official",
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Resolveer serie- en seizoenscontext met fallback over providers.

        Retourneert o.a.:
        - series_meta
        - tvdb_series_id
        - tmdb_series_id
        - tvdb_season_id
        - season_type_used
        - diagnostics
        """
        diagnostics: List[str] = []
        series_meta = self.lookup_series(title, year_hint=year_hint, imdb_id=imdb_id)
        tvdb_series_id = series_meta.tvdb_series_id
        tmdb_series_id = series_meta.tmdb_id
        resolved_type: Optional[str] = None
        resolved_season_id: Optional[int] = None

        resolved_imdb_id = imdb_id or series_meta.imdb_id

        if self._tvdb is not None and tvdb_series_id is None and resolved_imdb_id:
            try:
                tvdb_series_id = self._tvdb.find_series_id_by_imdb(resolved_imdb_id)
                diagnostics.append(f"tvdb-series-via-imdb={tvdb_series_id}")
            except Exception as exc:
                diagnostics.append(f"tvdb-series-imdb-error={exc}")

        if self._tvdb is not None and tvdb_series_id is None:
            for variant in title_search_variants(title):
                try:
                    finder = getattr(self._tvdb, "find_series_id_by_name_advanced", None)
                    if callable(finder):
                        sid_candidate = finder(variant, year_hint=year_hint, imdb_id=resolved_imdb_id)
                        if isinstance(sid_candidate, int):
                            sid = sid_candidate
                        else:
                            sid = self._tvdb.find_series_id_by_name(variant)
                    else:
                        sid = self._tvdb.find_series_id_by_name(variant)
                    diagnostics.append(f"tvdb-series-via-title:{variant}={sid}")
                except Exception as exc:
                    diagnostics.append(f"tvdb-series-title-error:{variant}={exc}")
                    sid = None
                if sid:
                    tvdb_series_id = sid
                    break

        if self._tvdb is not None and tvdb_series_id is not None:
            for season_type in _season_types_to_try(preferred_season_type):
                mapping = self.lookup_seasons_map(tvdb_series_id, season_type=season_type) or {}
                diagnostics.append(
                    f"tvdb-seasons-map:type={season_type}:count={len(mapping)}"
                )
                if not mapping:
                    continue
                sid = mapping.get(season_number)
                if sid:
                    resolved_type = season_type
                    resolved_season_id = sid
                    diagnostics.append(
                        f"tvdb-season-found:type={season_type}:season={season_number}:id={sid}"
                    )
                    break

        if resolved_season_id is None:
            diagnostics.append(
                f"tvdb-season-missing:season={season_number}:preferred={preferred_season_type}"
            )

        return {
            "series_meta": series_meta,
            "tvdb_series_id": tvdb_series_id,
            "tmdb_series_id": tmdb_series_id,
            "tvdb_season_id": resolved_season_id,
            "season_type_used": resolved_type,
            "diagnostics": diagnostics,
        }

    # ------------------------------------------------------------------
    # Afleveringen
    # ------------------------------------------------------------------

    def lookup_episodes(
        self,
        tvdb_season_id: Optional[int] = None,
        season_number: Optional[int] = None,
        omdb_series_title: Optional[str] = None,
        omdb_year_hint: Optional[int] = None,
        tmdb_series_id: Optional[int] = None,
    ) -> Dict[int, EpisodeMeta]:
        """
        Haal afleveringen op voor één seizoen.

        Strategie:
        - TVDB primair (nummering, titels, airdate, cast).
        - TMDb co-primair: verrijking van episodes wanneer TVDB ontbreekt of
          wanneer een TMDb-ID beschikbaar is.
        - OMDb-seizoen-verrijking is niet beschikbaar op episode-niveau via OMDb.

        Geeft een dict {episode_nummer: EpisodeMeta} terug.
        """
        # Cache-sleutel combineert beide IDs
        cache_key = f"orch:episodes:{tvdb_season_id}:{tmdb_series_id}:{season_number}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return {}
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        log.info(
            "Orchestrator: episodes-lookup tvdb_season_id=%s tmdb_series_id=%s season=%s",
            tvdb_season_id,
            tmdb_series_id,
            season_number,
        )

        # --- TVDB (co-primair: nummering/structuur) ---
        tvdb_episodes: Dict[int, Any] = {}
        if self._tvdb is not None and tvdb_season_id is not None:
            try:
                tvdb_episodes = self._tvdb.fetch_episodes(
                    tvdb_season_id,
                    expected_season_num=season_number,
                )
            except Exception as exc:
                log.warning("Orchestrator: TVDB episodes fout: %s", exc)

        # --- TMDb (co-primair: verrijking / fallback wanneer geen TVDB) ---
        tmdb_episodes: Dict[int, Any] = {}
        if self._tmdb is not None and tmdb_series_id is not None and season_number is not None:
            try:
                tmdb_episodes = self._tmdb.fetch_season_episodes(tmdb_series_id, season_number)
                log.debug(
                    "Orchestrator: TMDb episodes season=%d count=%d",
                    season_number,
                    len(tmdb_episodes),
                )
            except Exception as exc:
                log.warning("Orchestrator: TMDb episodes fout: %s", exc)

        if not tvdb_episodes and not tmdb_episodes:
            log.info(
                "Orchestrator: geen episodes gevonden tvdb_season_id=%s tmdb_series_id=%s",
                tvdb_season_id,
                tmdb_series_id,
            )
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return {}

        # Bouw EpisodeMeta: merge TVDB (primair) met TMDb (verrijking)
        all_ep_nums = set(tvdb_episodes.keys()) | set(tmdb_episodes.keys())
        result: Dict[int, EpisodeMeta] = {}
        for ep_num in all_ep_nums:
            tvdb_data = tvdb_episodes.get(ep_num)
            tmdb_data = tmdb_episodes.get(ep_num)
            meta = self._build_episode_meta(
                ep_num=ep_num,
                season_number=season_number,
                tvdb_data=tvdb_data,
                tmdb_data=tmdb_data,
            )
            result[ep_num] = meta

        if self._cache is not None:
            self._cache.set(cache_key, result)

        log.info(
            "Orchestrator: %d episodes gevonden voor season=%s",
            len(result),
            season_number,
        )
        return result

    # ------------------------------------------------------------------
    # Interne bouw-methoden
    # ------------------------------------------------------------------

    @staticmethod
    def _build_movie_meta(
        tmdb_data: Optional[Dict[str, Any]] = None,
        omdb_data: Optional[Dict[str, Any]] = None,
    ) -> MovieMeta:
        """
        Bouw een MovieMeta door TMDb (primair) en OMDb (secundair) samen te voegen.

        TMDb levert rijke structuurdata; OMDb verrijkt met IMDb-rating en stemmen.
        """
        if not tmdb_data and not omdb_data:
            return MovieMeta()

        conflicts: List[ConflictRecord] = []

        def _resolve(field: str, pv: Any, sv: Any, ps: str, ss: str) -> Any:
            chosen, conflict = MetadataOrchestrator._resolve_field(
                field, pv, ps, sv, ss, _MOVIE_FIELD_PRIORITY
            )
            if conflict:
                conflicts.append(conflict)
            return chosen

        # Kies de primaire bron voor de meeste velden (TMDb wint)
        tmdb = tmdb_data or {}
        omdb = omdb_data or {}

        title = _resolve("title", tmdb.get("title"), omdb.get("title"), "tmdb", "omdb")
        year = _resolve("year", tmdb.get("year"), omdb.get("year"), "tmdb", "omdb")
        overview = _resolve("overview", tmdb.get("overview"), omdb.get("overview"), "tmdb", "omdb")
        runtime = _resolve("runtime", tmdb.get("runtime"), omdb.get("runtime"), "tmdb", "omdb")
        genres = _resolve("genres", tmdb.get("genres") or [], omdb.get("genres") or [], "tmdb", "omdb")
        directors = _resolve("directors", tmdb.get("directors") or [], omdb.get("directors") or [], "tmdb", "omdb")
        writers = _resolve("writers", tmdb.get("writers") or [], omdb.get("writers") or [], "tmdb", "omdb")
        cast = _resolve("cast", tmdb.get("cast") or [], omdb.get("cast") or [], "tmdb", "omdb")
        # IMDb-rating: OMDb is leidend (echte IMDb-score); TMDb heeft vote_average
        rating = _resolve("rating", omdb.get("rating"), tmdb.get("rating"), "omdb", "tmdb")
        votes = _resolve("votes", omdb.get("votes"), tmdb.get("votes"), "omdb", "tmdb")
        # IMDb-ID: OMDb is doorgaans betrouwbaarder voor IMDb-ID
        imdb_id = _resolve("imdb_id", omdb.get("imdb_id"), tmdb.get("imdb_id"), "omdb", "tmdb")

        # tmdb_id bewaren als aanvullend veld
        tmdb_id = tmdb.get("tmdb_id")

        # Bepaal bron-label
        if tmdb_data and omdb_data:
            source = "tmdb+omdb"
        elif tmdb_data:
            source = "tmdb"
        else:
            source = "omdb"

        source_id = str(tmdb_id) if tmdb_id else imdb_id

        movie = MovieMeta(
            title=title or None,
            year=year,
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            overview=overview or None,
            runtime=runtime,
            genres=genres or [],
            directors=directors or [],
            writers=writers or [],
            cast=cast or [],
            rating=rating,
            votes=votes,
            source=source,
            source_id=source_id,
        )
        movie.conflicts = conflicts
        movie.compute_confidence()
        return movie

    @staticmethod
    def _build_series_meta(
        tvdb_series_id: Optional[int],
        tvdb_title: str,
        tvdb_year: Optional[int],
        omdb_data: Optional[Dict[str, Any]],
        imdb_id: Optional[str],
        tmdb_data: Optional[Dict[str, Any]] = None,
        tmdb_series_id: Optional[int] = None,
    ) -> SeriesMeta:
        """
        Bouw een SeriesMeta door TMDb, TVDB en OMDb-data samen te voegen.
        TMDb is co-primair voor titels/meta; TVDB levert structuur-IDs; OMDb verrijkt.
        """
        series = SeriesMeta()
        conflicts: List[ConflictRecord] = []

        def _resolve(field: str, pv: Any, sv: Any, ps: str, ss: str) -> Any:
            chosen, conflict = MetadataOrchestrator._resolve_field(
                field, pv, ps, sv, ss, _SERIES_FIELD_PRIORITY
            )
            if conflict:
                conflicts.append(conflict)
            return chosen

        tmdb = tmdb_data or {}
        omdb = omdb_data or {}

        # --- title: TMDb > OMDb > tvdb_title-hint ---
        tmdb_title = tmdb.get("title") or None
        omdb_title = omdb.get("title") or None
        # Eerst TMDb vs OMDb
        title = _resolve("title", tmdb_title, omdb_title, "tmdb", "omdb")
        # Daarna de winnaar vs de lokale naam-hint (tvdb_title)
        if not title and tvdb_title:
            title = tvdb_title
        elif title and tvdb_title and title.lower() != tvdb_title.lower():
            conflicts.append(ConflictRecord(
                field_name="title",
                primary_value=title,
                secondary_value=tvdb_title,
                chosen_value=title,
                reason=(
                    f"Gekozen API-titel ({title!r}) heeft hogere betrouwbaarheid "
                    f"dan de lokale naam-hint ({tvdb_title!r})."
                ),
            ))
        series.title = title

        # --- year: TMDb > OMDb > tvdb_year-hint ---
        tmdb_year = tmdb.get("year")
        omdb_year = omdb.get("year")
        year = _resolve("year", tmdb_year, omdb_year, "tmdb", "omdb")
        if not year:
            year = tvdb_year
        elif tvdb_year and year != tvdb_year:
            conflicts.append(ConflictRecord(
                field_name="year",
                primary_value=year,
                secondary_value=tvdb_year,
                chosen_value=year,
                reason="API-jaar heeft hogere betrouwbaarheid dan de lokale jaar-hint (mapnaam).",
            ))
        series.year = year

        # --- imdb_id: OMDb > TMDb > gegeven hint ---
        omdb_imdb = omdb.get("imdb_id")
        tmdb_imdb = tmdb.get("imdb_id")
        imdb_chosen = _resolve("imdb_id", omdb_imdb, tmdb_imdb, "omdb", "tmdb")
        series.imdb_id = imdb_chosen or imdb_id

        # --- tvdb_series_id ---
        series.tvdb_series_id = tvdb_series_id

        # --- tmdb_id ---
        series.tmdb_id = tmdb_series_id or tmdb.get("tmdb_id")

        # --- overview: TMDb > OMDb ---
        series.overview = _resolve("overview", tmdb.get("overview"), omdb.get("overview"), "tmdb", "omdb")

        # --- genres: TMDb > OMDb ---
        series.genres = _resolve("genres", tmdb.get("genres") or [], omdb.get("genres") or [], "tmdb", "omdb") or []

        # --- cast: TMDb > OMDb ---
        series.cast = _resolve("cast", tmdb.get("cast") or [], omdb.get("cast") or [], "tmdb", "omdb") or []

        # --- source ---
        sources = []
        if tmdb_data:
            sources.append("tmdb")
        if tvdb_series_id:
            sources.append("tvdb")
        if omdb_data:
            sources.append("omdb")
        series.source = "+".join(sources) if sources else None

        series.source_id = (
            str(series.tmdb_id) if series.tmdb_id
            else (str(tvdb_series_id) if tvdb_series_id else (imdb_chosen or imdb_id))
        )
        series.conflicts = conflicts
        series.compute_confidence()
        return series

    @staticmethod
    def _build_episode_meta(
        ep_num: int,
        season_number: Optional[int],
        tvdb_data: Optional[Dict[str, Any]],
        tmdb_data: Optional[Dict[str, Any]] = None,
    ) -> EpisodeMeta:
        """
        Bouw EpisodeMeta vanuit TVDB (primair) en/of TMDb (co-primair) data.

        TVDB levert nummering/structuur; TMDb verrijkt met betere overviews en cast.
        """
        conflicts: List[ConflictRecord] = []

        def _resolve(field: str, pv: Any, ps: str, sv: Any, ss: str) -> Any:
            chosen, conflict = MetadataOrchestrator._resolve_field(
                field, pv, ps, sv, ss, _EPISODE_FIELD_PRIORITY
            )
            if conflict:
                conflicts.append(conflict)
            return chosen

        tvdb = tvdb_data or {}
        tmdb = tmdb_data or {}

        # Bron-label
        if tvdb_data and tmdb_data:
            source = "tvdb+tmdb"
        elif tvdb_data:
            source = "tvdb"
        else:
            source = "tmdb"

        tvdb_ep_id = tvdb.get("tvdb_episode_id")
        tmdb_ep_id = tmdb.get("tmdb_episode_id")

        meta = EpisodeMeta(
            episode_number=ep_num,
            season_number=season_number,
            title=_resolve("title", tvdb.get("title"), "tvdb", tmdb.get("title"), "tmdb"),
            overview=_resolve("overview", tvdb.get("overview"), "tvdb", tmdb.get("overview"), "tmdb"),
            airdate=_resolve("airdate", tvdb.get("airdate"), "tvdb", tmdb.get("airdate"), "tmdb"),
            runtime=_resolve("runtime", tvdb.get("runtime"), "tvdb", tmdb.get("runtime"), "tmdb"),
            directors=_resolve("directors", tvdb.get("directors") or [], "tvdb", tmdb.get("directors") or [], "tmdb") or [],
            writers=_resolve("writers", tvdb.get("writers") or [], "tvdb", tmdb.get("writers") or [], "tmdb") or [],
            genres=tvdb.get("genres") or tmdb.get("genres") or [],
            cast=_resolve("cast", tvdb.get("cast") or [], "tvdb", tmdb.get("cast") or [], "tmdb") or [],
            tvdb_episode_id=tvdb_ep_id,
            source=source,
            source_id=str(tvdb_ep_id or tmdb_ep_id or ep_num),
        )
        meta.conflicts = conflicts
        meta.compute_confidence()
        return meta

    # ------------------------------------------------------------------
    # Conflict-merge hulpfunctie (generiek)
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_field(
        field_name: str,
        primary_value: Any,
        primary_source: str,
        secondary_value: Any,
        secondary_source: str,
        priority_table: Dict[str, Dict[str, int]],
    ) -> Tuple[Any, Optional[ConflictRecord]]:
        """
        Los een veld-conflict op aan de hand van de prioriteitstabel.

        Geeft (gekozen_waarde, ConflictRecord | None) terug.
        """
        if not primary_value and not secondary_value:
            return None, None
        if primary_value and not secondary_value:
            return primary_value, None
        if not primary_value and secondary_value:
            return secondary_value, None

        # Beide zijn gevuld – check of er een conflict is
        if primary_value == secondary_value:
            return primary_value, None

        # Waarden wijken af → kies op basis van prioriteit
        field_prio = priority_table.get(field_name, {})
        p_prio = field_prio.get(primary_source, 0)
        s_prio = field_prio.get(secondary_source, 0)

        if p_prio >= s_prio:
            chosen = primary_value
            reason = (
                f"Primaire bron '{primary_source}' heeft gelijke of hogere prioriteit "
                f"({p_prio} >= {s_prio}) dan '{secondary_source}' voor veld '{field_name}'."
            )
        else:
            chosen = secondary_value
            reason = (
                f"Secundaire bron '{secondary_source}' heeft hogere prioriteit "
                f"({s_prio} > {p_prio}) dan '{primary_source}' voor veld '{field_name}'."
            )

        conflict = ConflictRecord(
            field_name=field_name,
            primary_value=primary_value,
            secondary_value=secondary_value,
            chosen_value=chosen,
            reason=reason,
        )
        log.info(
            "Conflict veld=%r %s=%r vs %s=%r → %r (%s)",
            field_name,
            primary_source,
            primary_value,
            secondary_source,
            secondary_value,
            chosen,
            reason,
        )
        return chosen, conflict
