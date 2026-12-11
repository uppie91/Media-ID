"""
TMDb (The Movie Database) provider-adapter.

Gebruikt de ``tmdbv3api`` library om filmdata, serie-info en
afleveringen op te halen.  De library wrapet de TMDb REST API v3.

Authenticatie:
    Stel ``tmdbv3api.TMDb().api_key`` in vóór het gebruik van deze provider,
    **of** geef de ``api_key`` parameter mee bij instantiatie
    (aanbevolen voor testbaarheid).

Documentatie TMDb API:
    https://developers.themoviedb.org/3/getting-started/introduction
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

# Lazy import: tmdbv3api is een optionele dependency.
try:
    from tmdbv3api import Find, Movie, Search, Season, TMDb, TV
    _TMDBV3API_AVAILABLE = True
except ImportError:                     # pragma: no cover
    Find = Movie = Search = Season = TMDb = TV = None  # type: ignore[assignment]
    _TMDBV3API_AVAILABLE = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _obj_get(obj: Any, key: str, default: Any = None) -> Any:
    """Haal een key op uit dict-achtige of object-achtige data."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    if hasattr(obj, key):
        return getattr(obj, key)
    getter = getattr(obj, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except TypeError:
            try:
                return getter(key)
            except Exception:
                return default
    return getattr(obj, key, default)


def _iter_list(value: Any) -> List[Any]:
    """Converteer lijst-achtige wrappers (zoals tmdbv3api AsObj) naar list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (dict, str, bytes)):
        return []
    try:
        return list(value)
    except Exception:
        return []


def _normalize_title_for_match(value: Any) -> str:
    if not value:
        return ""
    s = str(value).lower()
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_year(val: Any, fallback: Optional[int] = None) -> Optional[int]:
    """Extraheer het eerste 4-cijferig jaar uit een datum-string (YYYY-MM-DD)."""
    if not val:
        return fallback
    try:
        return int(str(val)[:4])
    except Exception:
        return fallback


def _parse_runtime(val: Any) -> Optional[int]:
    """Converteer runtime naar int minuten."""
    if val is None:
        return None
    try:
        return int(val)
    except Exception:
        return None


def _parse_genres(genres_raw: Any) -> List[str]:
    """Converteer TMDb-genre-lijst [{"id":…,"name":…}] naar een lijst strings."""
    genres = _iter_list(genres_raw)
    if not genres:
        return []
    names: List[str] = []
    for genre in genres:
        name = _obj_get(genre, "name")
        if name:
            names.append(str(name).strip())
    return names


def _parse_cast(credits_raw: Any, max_cast: int = 15) -> List[Dict[str, str]]:
    """
    Normaliseer een TMDb-credits-dict naar [{"name":…,"role":…}].

    credits_raw is het dict/object dat door TMDb wordt teruggegeven,
    bijv. {"cast": [{"name": "…", "character": "…"}, …], "crew": […]}
    """
    if not credits_raw:
        return []
    cast = _iter_list(_obj_get(credits_raw, "cast"))
    result: List[Dict[str, str]] = []
    for member in cast[:max_cast]:
        name = _obj_get(member, "name") or _obj_get(member, "original_name") or ""
        role = _obj_get(member, "character") or ""
        if name:
            result.append({"name": str(name).strip(), "role": str(role).strip()})
    return result


def _parse_crew_role(credits_raw: Any, job: str) -> List[str]:
    """Haal een specifieke crew-rol op uit een credits-dict (bijv. "Director")."""
    if not credits_raw:
        return []
    crew = _iter_list(_obj_get(credits_raw, "crew"))
    names: List[str] = []
    for member in crew:
        member_job = str(_obj_get(member, "job", "")).lower()
        member_name = _obj_get(member, "name")
        if member_job == job.lower() and member_name:
            names.append(str(member_name).strip())
    return names


def _norm_date(v: Any) -> Optional[str]:
    if not v:
        return None
    s = str(v).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else (s[:10] if len(s) >= 10 else None)


# ---------------------------------------------------------------------------
# TMDbProvider
# ---------------------------------------------------------------------------

class TMDbProvider:
    """
    Provider-adapter voor The Movie Database (TMDb).

    Parameters
    ----------
    api_key:
        TMDb API-sleutel (v3 auth).  Verplicht voor alle live-aanroepen.
    cache:
        Optionele TTLCache-instantie.
    language:
        ISO 639-1 taalcode voor responses (standaard ``"en"``; gebruik
        ``"nl"`` als de originele taal Nederlands is).
    """

    def __init__(
        self,
        api_key: str,
        cache: Any = None,       # TTLCache (optioneel)
        language: str = "en",
    ):
        self.api_key = api_key
        self._cache = cache
        self.language = language
        self._tmdb_client = None
        self._search = None
        self._find = None
        self._movie = None
        self._tv = None
        self._season = None

        if _TMDBV3API_AVAILABLE and api_key:
            self._tmdb_client = TMDb()
            self._tmdb_client.api_key = api_key
            self._tmdb_client.language = language
            self._search = Search()
            self._find = Find()
            self._movie = Movie()
            self._tv = TV()
            self._season = Season()

    # ------------------------------------------------------------------
    # Public API — Films
    # ------------------------------------------------------------------

    @staticmethod
    def _search_candidate_score(
        item: Any,
        query_title: str,
        year_hint: Optional[int],
        media_type: str,
    ) -> int:
        score = 0
        if media_type == "movie":
            item_title = _obj_get(item, "title") or _obj_get(item, "original_title")
            item_year = _parse_year(_obj_get(item, "release_date"))
        else:
            item_title = _obj_get(item, "name") or _obj_get(item, "original_name")
            item_year = _parse_year(_obj_get(item, "first_air_date"))

        norm_item = _normalize_title_for_match(item_title)
        norm_query = _normalize_title_for_match(query_title)
        if norm_item and norm_query:
            if norm_item == norm_query:
                score += 100
            elif norm_item.startswith(norm_query) or norm_query.startswith(norm_item):
                score += 80
            elif norm_query in norm_item or norm_item in norm_query:
                score += 60

        if year_hint is not None and item_year is not None:
            delta = abs(item_year - year_hint)
            if delta == 0:
                score += 50
            elif delta == 1:
                score += 25
            elif delta <= 3:
                score += 10
            else:
                score -= min(delta, 20)
        return score

    def _pick_best_search_result(
        self,
        results: List[Any],
        query_title: str,
        year_hint: Optional[int],
        media_type: str,
    ) -> Optional[Any]:
        if not results:
            return None
        ranked = sorted(
            results,
            key=lambda item: self._search_candidate_score(item, query_title, year_hint, media_type),
            reverse=True,
        )
        return ranked[0] if ranked else None

    def fetch_movie(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Haal filmdata op via TMDb.

        Probeert eerst via IMDb-ID (exacte match), daarna via titel-zoekopdracht.
        Geeft een genormaliseerd dict terug of *None* bij niet gevonden.
        """
        if not self._is_usable():
            return None

        # 1) Ophalen via IMDb-ID (meest betrouwbaar)
        if imdb_id:
            result = self._fetch_movie_by_imdb_id(imdb_id)
            if result:
                return result

        # 2) Zoekopdracht op titel
        return self._fetch_movie_by_search(title, year_hint=year_hint)

    def search_movies(self, title: str, year_hint: Optional[int] = None) -> List[Dict[str, Any]]:
        """Zoek films op titel; geeft een lijst van kandidaat-dicts terug."""
        if not self._is_usable():
            return []

        cache_key = f"tmdb:search_movie:{title.lower()}:{year_hint}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            kwargs: Dict[str, Any] = {"term": title}
            if year_hint:
                kwargs["year"] = year_hint
            search = self._search
            if search is None:
                return []
            search_results = search.movies(**kwargs)
            results = []
            for item in _iter_list(search_results):
                tmdb_id = _obj_get(item, "id")
                if not tmdb_id:
                    continue
                results.append({
                    "title": _obj_get(item, "title") or _obj_get(item, "original_title") or "",
                    "year": _parse_year(_obj_get(item, "release_date")),
                    "tmdb_id": tmdb_id,
                    "imdb_id": None,  # niet beschikbaar in zoekresultaten
                    "media_type": "movie",
                })
            if results:
                self._cache_set(cache_key, results)
            else:
                self._cache_set_negative(cache_key)
            return results
        except Exception as exc:
            log.warning("TMDb: search_movies fout title=%r: %s", title, exc)
            return []

    # ------------------------------------------------------------------
    # Public API — Series
    # ------------------------------------------------------------------

    def fetch_series(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Haal serie-metadata op via TMDb.

        Probeert eerst via IMDb-ID (exacte match), daarna via titel-zoekopdracht.
        """
        if not self._is_usable():
            return None

        # 1) Via IMDb-ID
        if imdb_id:
            result = self._fetch_series_by_imdb_id(imdb_id)
            if result:
                return result

        # 2) Via zoekterm
        return self._fetch_series_by_search(title, year_hint=year_hint)

    def search_series(self, title: str, year_hint: Optional[int] = None) -> List[Dict[str, Any]]:
        """Zoek TV-series op titel."""
        if not self._is_usable():
            return []

        cache_key = f"tmdb:search_tv:{title.lower()}:{year_hint}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            kwargs: Dict[str, Any] = {"term": title}
            if year_hint:
                kwargs["release_year"] = year_hint
            search = self._search
            if search is None:
                return []
            search_results = search.tv_shows(**kwargs)
            results = []
            for item in _iter_list(search_results):
                tmdb_id = _obj_get(item, "id")
                if not tmdb_id:
                    continue
                results.append({
                    "title": _obj_get(item, "name") or _obj_get(item, "original_name") or "",
                    "year": _parse_year(_obj_get(item, "first_air_date")),
                    "tmdb_id": tmdb_id,
                    "imdb_id": None,
                    "media_type": "series",
                })
            if results:
                self._cache_set(cache_key, results)
            else:
                self._cache_set_negative(cache_key)
            return results
        except Exception as exc:
            log.warning("TMDb: search_series fout title=%r: %s", title, exc)
            return []

    def find_series_id_by_imdb(self, imdb_tt: str) -> Optional[int]:
        """
        Zoek de TMDb series-ID op via een IMDb-tt-code.
        Geeft de TMDb-id terug of *None*.
        """
        if not self._is_usable():
            return None

        cache_key = f"tmdb:imdb2tv:{imdb_tt}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            find = self._find
            if find is None:
                return None
            find_result = find.find_by_imdb_id(imdb_tt)
            tv_results = _iter_list(_obj_get(find_result, "tv_results"))
            if tv_results:
                tmdb_id = _obj_get(tv_results[0], "id")
                if tmdb_id:
                    if self._cache is not None:
                        self._cache.set(cache_key, tmdb_id)
                    return int(tmdb_id)
        except Exception as exc:
            log.warning("TMDb: find_series_by_imdb fout imdb_id=%r: %s", imdb_tt, exc)

        if self._cache is not None:
            self._cache.set_negative(cache_key)
        return None

    def fetch_season_episodes(
        self,
        tmdb_series_id: int,
        season_number: int,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Haal afleveringen op voor één seizoen.
        Geeft een dict {ep_nummer: episode_dict} terug.
        """
        if not self._is_usable():
            return {}

        cache_key = f"tmdb:season:{tmdb_series_id}:{season_number}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return {}
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            # Determine series original language so Dutch-originals keep Dutch titles
            series_orig_lang = None
            try:
                try:
                    self._set_tmdb_language(self.language)
                    if self._tv is not None:
                        tv_parent = self._tv.details(tmdb_series_id)
                        series_orig_lang = getattr(tv_parent, "original_language", None)
                except Exception:
                    series_orig_lang = None

                self._set_tmdb_language(self.language)
                if self._season is None:
                    return {}
                season = self._season.details(
                    tmdb_series_id,
                    season_number,
                    append_to_response="credits",
                )
                episodes_raw = _iter_list(_obj_get(season, "episodes"))
                result: Dict[int, Dict[str, Any]] = {}
                for ep in episodes_raw:
                    ep_num = _obj_get(ep, "episode_number")
                    if ep_num is None:
                        continue
                    result[ep_num] = self._normalize_episode(ep, series_orig_lang)
                if result:
                    self._cache_set(cache_key, result)
                else:
                    # Lege afleveringenlijst NIET negatief cachen: het seizoen kan nog
                    # worden aangevuld (bijv. aangekondigde maar nog niet uitgebrachte
                    # seizoenen zoals Silo S3 of Star Trek: Strange New Worlds S4).
                    # Probeer zo nodig opnieuw met de Engelse taalinstelling als fallback.
                    if self.language != "en":
                        try:
                            self._set_tmdb_language("en")
                            season_en = self._season.details(
                                tmdb_series_id,
                                season_number,
                                append_to_response="credits",
                            )
                            episodes_raw_en = _iter_list(_obj_get(season_en, "episodes"))
                            for ep in episodes_raw_en:
                                ep_num = _obj_get(ep, "episode_number")
                                if ep_num is None:
                                    continue
                                result[ep_num] = self._normalize_episode(ep, series_orig_lang)
                            if result:
                                log.info(
                                    "TMDb: afleveringen gevonden via taal-fallback 'en' voor series_id=%d season=%d",
                                    tmdb_series_id,
                                    season_number,
                                )
                                self._cache_set(cache_key, result)
                        except Exception:
                            pass
                    if not result:
                        log.info(
                            "TMDb: geen afleveringen voor series_id=%d season=%d; niet negatief gecacht",
                            tmdb_series_id,
                            season_number,
                        )
                return result
            except Exception as exc:
                log.warning(
                    "TMDb: fetch_season_episodes fout series_id=%d season=%d: %s",
                    tmdb_series_id,
                    season_number,
                    exc,
                )
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return {}
            finally:
                self._set_tmdb_language(self.language)
        except Exception as exc:
            log.warning(
                "TMDb: fetch_season_episodes fout series_id=%d season=%d: %s",
                tmdb_series_id,
                season_number,
                exc,
            )
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return {}

    # ------------------------------------------------------------------
    # Interne ophaal-methoden
    # ------------------------------------------------------------------

    def _fetch_movie_by_imdb_id(self, imdb_id: str) -> Optional[Dict[str, Any]]:
        cache_key = f"tmdb:movie_imdb:{imdb_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            find = self._find
            if find is None:
                return None
            find_result = find.find_by_imdb_id(imdb_id)
            movie_results = _iter_list(_obj_get(find_result, "movie_results"))
            if not movie_results:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            tmdb_id = _obj_get(movie_results[0], "id")
            if not tmdb_id:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            result = self._fetch_movie_by_tmdb_id(tmdb_id, imdb_id=imdb_id)
            if result:
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            else:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_movie_by_imdb_id fout imdb_id=%r: %s", imdb_id, exc)
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

    def _fetch_movie_by_search(
        self,
        title: str,
        year_hint: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        cache_key = f"tmdb:movie_search:{title.lower()}:{year_hint}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            search = self._search
            if search is None:
                return None
            kwargs: Dict[str, Any] = {"term": title}
            if year_hint:
                kwargs["year"] = year_hint
            results = _iter_list(search.movies(**kwargs))
            if not results:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            best = self._pick_best_search_result(results, title, year_hint, media_type="movie")
            if best is None:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            tmdb_id = _obj_get(best, "id")
            if not tmdb_id:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            result = self._fetch_movie_by_tmdb_id(tmdb_id)
            if result:
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            else:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_movie_by_search fout title=%r: %s", title, exc)
            return None

    def _fetch_movie_by_tmdb_id(
        self,
        tmdb_id: int,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Haal volledige filminfo op via TMDb-ID inclusief credits."""
        cache_key = f"tmdb:movie:{tmdb_id}"
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            if self._movie is None:
                return None
            movie = self._movie.details(tmdb_id, append_to_response="credits")
            result = self._normalize_movie(movie, tmdb_id=tmdb_id, imdb_id=imdb_id)
            if result:
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_movie_by_tmdb_id fout tmdb_id=%d: %s", tmdb_id, exc)
            return None

    def _fetch_series_by_imdb_id(self, imdb_id: str) -> Optional[Dict[str, Any]]:
        cache_key = f"tmdb:series_imdb:{imdb_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            find = self._find
            if find is None:
                return None
            find_result = find.find_by_imdb_id(imdb_id)
            tv_results = _iter_list(_obj_get(find_result, "tv_results"))
            if not tv_results:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            tmdb_id = _obj_get(tv_results[0], "id")
            if not tmdb_id:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            result = self._fetch_series_by_tmdb_id(tmdb_id)
            if result:
                if result.get("imdb_id") is None:
                    result["imdb_id"] = imdb_id
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            else:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_series_by_imdb_id fout imdb_id=%r: %s", imdb_id, exc)
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

    def _fetch_series_by_search(
        self,
        title: str,
        year_hint: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        cache_key = f"tmdb:series_search:{title.lower()}:{year_hint}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            search = self._search
            if search is None:
                return None
            kwargs: Dict[str, Any] = {"term": title}
            if year_hint:
                kwargs["release_year"] = year_hint
            results = _iter_list(search.tv_shows(**kwargs))
            if not results:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            best = self._pick_best_search_result(results, title, year_hint, media_type="series")
            if best is None:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            tmdb_id = _obj_get(best, "id")
            if not tmdb_id:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
                return None
            result = self._fetch_series_by_tmdb_id(tmdb_id)
            if result:
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            else:
                if self._cache is not None:
                    self._cache.set_negative(cache_key)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_series_by_search fout title=%r: %s", title, exc)
            return None

    def _fetch_series_by_tmdb_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        """Haal volledige serie-info op via TMDb-ID inclusief credits."""
        cache_key = f"tmdb:series:{tmdb_id}"
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            self._set_tmdb_language(self.language)
            if self._tv is None:
                return None
            tv = self._tv.details(tmdb_id, append_to_response="credits,external_ids")
            result = self._normalize_series(tv, tmdb_id=tmdb_id)
            if result:
                if self._cache is not None:
                    self._cache.set(cache_key, result)
            return result
        except Exception as exc:
            log.warning("TMDb: _fetch_series_by_tmdb_id fout tmdb_id=%d: %s", tmdb_id, exc)
            return None

    # ------------------------------------------------------------------
    # Normalisatie
    # ------------------------------------------------------------------

    def _normalize_movie(
        self,
        movie_obj: Any,
        tmdb_id: int,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Normaliseer een TMDb movie-details object naar een genormaliseerd dict."""
        orig_lang = getattr(movie_obj, "original_language", None)
        if str(orig_lang).lower() == "nl":
            title = getattr(movie_obj, "original_title", None) or getattr(movie_obj, "title", None)
        else:
            title = getattr(movie_obj, "title", None) or getattr(movie_obj, "original_title", None)
        if not title:
            return None

        release_date = getattr(movie_obj, "release_date", None)
        runtime = _parse_runtime(getattr(movie_obj, "runtime", None))
        genres_raw = getattr(movie_obj, "genres", None)
        overview = getattr(movie_obj, "overview", None) or ""

        # IMDb-ID uit external_ids als niet al gegeven
        resolved_imdb_id = imdb_id
        if not resolved_imdb_id:
            ext = getattr(movie_obj, "imdb_id", None)
            if ext and re.match(r"^tt\d{7,8}$", str(ext).strip().lower()):
                resolved_imdb_id = str(ext).strip().lower()

        # Credits
        credits_raw = getattr(movie_obj, "credits", None)
        cast = _parse_cast(credits_raw)
        directors = _parse_crew_role(credits_raw, "Director")
        writers = _parse_crew_role(credits_raw, "Writer") or _parse_crew_role(credits_raw, "Screenplay")

        # Rating (TMDb vote_average 0–10)
        rating: Optional[float] = None
        try:
            va = getattr(movie_obj, "vote_average", None)
            if va is not None:
                rating = float(va)
        except Exception:
            pass

        votes: Optional[int] = None
        try:
            vc = getattr(movie_obj, "vote_count", None)
            if vc is not None:
                votes = int(vc)
        except Exception:
            pass

        return {
            "title": str(title).strip(),
            "year": _parse_year(release_date),
            "imdb_id": resolved_imdb_id,
            "tmdb_id": tmdb_id,
            "overview": str(overview).strip() if overview else "",
            "runtime": runtime,
            "genres": _parse_genres(genres_raw),
            "directors": directors,
            "writers": writers,
            "cast": cast,
            "rating": rating,
            "votes": votes,
            "media_type": "movie",
            "_raw": {
                "tmdb_id": tmdb_id,
                "release_date": release_date,
            },
        }

    def _normalize_series(
        self,
        tv_obj: Any,
        tmdb_id: int,
    ) -> Optional[Dict[str, Any]]:
        """Normaliseer een TMDb TV-details object naar een genormaliseerd dict."""
        orig_lang = getattr(tv_obj, "original_language", None)
        if str(orig_lang).lower() == "nl":
            title = getattr(tv_obj, "original_name", None) or getattr(tv_obj, "name", None)
        else:
            title = (
                getattr(tv_obj, "name", None)
                or getattr(tv_obj, "original_name", None)
            )
        if not title:
            return None

        first_air_date = getattr(tv_obj, "first_air_date", None)
        genres_raw = getattr(tv_obj, "genres", None)
        overview = getattr(tv_obj, "overview", None) or ""

        # IMDb-ID uit external_ids
        imdb_id: Optional[str] = None
        ext_ids = getattr(tv_obj, "external_ids", None) or {}
        raw_imdb = _obj_get(ext_ids, "imdb_id") or ""
        if re.match(r"^tt\d{7,8}$", str(raw_imdb).strip().lower()):
            imdb_id = str(raw_imdb).strip().lower()

        # Credits
        credits_raw = getattr(tv_obj, "credits", None)
        cast = _parse_cast(credits_raw)

        return {
            "title": str(title).strip(),
            "year": _parse_year(first_air_date),
            "imdb_id": imdb_id,
            "tmdb_id": tmdb_id,
            "overview": str(overview).strip() if overview else "",
            "genres": _parse_genres(genres_raw),
            "cast": cast,
            "media_type": "series",
            "_raw": {
                "tmdb_id": tmdb_id,
                "first_air_date": first_air_date,
            },
        }

    @staticmethod
    def _normalize_episode(ep: Any, series_original_language: Optional[str] = None) -> Dict[str, Any]:
        """Normaliseer een ruwe TMDb-episode-dict naar een genormaliseerd dict.

        If the parent series original language is Dutch ("nl"), prefer the
        episode's original_name/original_title so Dutch originals keep Dutch
        titles regardless of the requested localization language.
        """
        credits_raw = _obj_get(ep, "credits") or {}
        cast = _parse_cast(credits_raw) if credits_raw else []
        directors: List[str] = []
        writers: List[str] = []
        if credits_raw:
            directors = _parse_crew_role(credits_raw, "Director")
            writers = _parse_crew_role(credits_raw, "Writer") or _parse_crew_role(credits_raw, "Screenplay")

        # Title selection: prefer original (Dutch) title when series original
        # language is Dutch; otherwise prefer the localized "name" field.
        try:
            if series_original_language and str(series_original_language).lower() == "nl":
                title = (
                    _obj_get(ep, "original_name")
                    or _obj_get(ep, "original_title")
                    or _obj_get(ep, "name")
                    or _obj_get(ep, "title")
                    or ""
                )
            else:
                title = (
                    _obj_get(ep, "name")
                    or _obj_get(ep, "original_name")
                    or _obj_get(ep, "title")
                    or _obj_get(ep, "original_title")
                    or ""
                )
        except Exception:
            title = _obj_get(ep, "name") or _obj_get(ep, "title") or ""

        return {
            "title": title,
            "overview": _obj_get(ep, "overview") or "",
            "airdate": _norm_date(_obj_get(ep, "air_date")),
            "runtime": _parse_runtime(_obj_get(ep, "runtime")),
            "tmdb_episode_id": _obj_get(ep, "id"),
            "directors": directors,
            "writers": writers,
            "genres": [],  # TMDb geeft geen genres per aflevering
            "cast": cast,
            "_raw": ep,
        }

    # ------------------------------------------------------------------
    # Cache-hulpfuncties
    # ------------------------------------------------------------------

    def _cache_get(self, key: str) -> Optional[Any]:
        if self._cache is None:
            return None
        if self._cache.is_negative(key):
            return []  # lege lijst als sentinel voor negatief gecachede zoekopdrachten
        return self._cache.get(key)

    def _cache_set(self, key: str, value: Any) -> None:
        if self._cache is not None:
            self._cache.set(key, value)

    def _cache_set_negative(self, key: str) -> None:
        if self._cache is not None:
            self._cache.set_negative(key)

    # ------------------------------------------------------------------
    # Bruikbaarheids-check
    # ------------------------------------------------------------------

    def _is_usable(self) -> bool:
        """Geeft True terug als de provider geconfigureerd en de library beschikbaar is."""
        if not _TMDBV3API_AVAILABLE:
            log.debug("TMDb: tmdbv3api niet geïnstalleerd")
            return False
        if not self.api_key:
            log.debug("TMDb: geen API-sleutel geconfigureerd")
            return False
        self._ensure_clients()
        if getattr(self, "_tmdb_client", None) is None:
            log.debug("TMDb: client-initialisatie mislukt")
            return False
        return True

    def _set_tmdb_language(self, language: str) -> None:
        """Zet de taal op de gedeelde tmdbv3api-client (globale instelling in library)."""
        tmdb_client = getattr(self, "_tmdb_client", None)
        if tmdb_client is not None and language:
            tmdb_client.language = language

    def _ensure_clients(self) -> None:
        """Initialiseer tmdbv3api clients lazy (ook voor tests met __new__)."""
        if not _TMDBV3API_AVAILABLE or not self.api_key:
            return
        if getattr(self, "_tmdb_client", None) is None:
            self._tmdb_client = TMDb()
            self._tmdb_client.api_key = self.api_key
            self._tmdb_client.language = getattr(self, "language", "en")
        if getattr(self, "_search", None) is None:
            self._search = Search()
        if getattr(self, "_find", None) is None:
            self._find = Find()
        if getattr(self, "_movie", None) is None:
            self._movie = Movie()
        if getattr(self, "_tv", None) is None:
            self._tv = TV()
        if getattr(self, "_season", None) is None:
            self._season = Season()
