"""
OMDb provider-adapter.

Wikkelt de bestaande OMDb-aanroepen en normaliseert de responses naar
de gestandaardiseerde metadata-modellen.

Opmerking: dit module hergebruikt de Requester-klasse die al in de
hoofdapplicatie aanwezig is.  Via dependency injection kan een eigen
Requester of mock worden meegegeven voor tests.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

OMDB_BASE = "https://www.omdbapi.com/"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_year(yr: Any, fallback: Optional[int] = None) -> Optional[int]:
    """Extraheer het eerste 4-cijferig jaar uit een OMDb jaar-string."""
    if not yr:
        return fallback
    try:
        return int(str(yr).split("–")[0].split("-")[0].strip()[:4])
    except Exception:
        return fallback


def _parse_runtime(val: Any) -> Optional[int]:
    """Converteer "90 min" of "90" naar int minuten."""
    if not val:
        return None
    m = re.search(r"(\d+)", str(val))
    return int(m.group(1)) if m else None


def _parse_list(val: Any) -> List[str]:
    """Zet een kommalijst-string om in een Python-lijst."""
    if not val or str(val).strip() in ("N/A", ""):
        return []
    return [s.strip() for s in str(val).split(",") if s.strip() and s.strip() != "N/A"]


def _parse_rating(val: Any) -> Optional[float]:
    try:
        f = float(str(val).replace(",", "."))
        if 0.0 <= f <= 10.0:
            return f
    except Exception:
        pass
    return None


def _parse_votes(val: Any) -> Optional[int]:
    if not val:
        return None
    try:
        return int(str(val).replace(",", "").replace(".", ""))
    except Exception:
        return None


def _is_valid_imdb_id(s: Any) -> bool:
    if not s:
        return False
    return bool(re.match(r"^tt\d{7,8}$", str(s).strip().lower()))


def _normalize_title_for_match(value: Any) -> str:
    if not value:
        return ""
    s = str(value).lower()
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# ---------------------------------------------------------------------------
# OMDbProvider
# ---------------------------------------------------------------------------

class OMDbProvider:
    """
    Dunne provider-laag boven OMDb.

    Parameters
    ----------
    api_key:
        OMDb API-sleutel.
    requester:
        Optionele Requester-instantie (dependency injection / testmock).
    cache:
        Optionele TTLCache-instantie.  Geeft *None* aan wanneer geen caching
        gewenst is (bijv. in unit-tests die HTTP willen mocken).
    """

    def __init__(
        self,
        api_key: str,
        requester: Any = None,   # Requester  (optioneel)
        cache: Any = None,       # TTLCache   (optioneel)
    ):
        self.api_key = api_key
        self._req = requester
        self._cache = cache

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch_movie(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Haal filmdata op via OMDb.

        Strategie:
        1. Als ``imdb_id`` opgegeven is, probeer directe OMDb-lookup via
           ``?i=<imdb_id>`` (meest betrouwbaar, accent-onafhankelijk).
        2. Daarna titelzoekopdracht via ``?t=<title>&type=movie``.

        Geeft een genormaliseerd dict terug of *None* bij niet gevonden.
        """
        if imdb_id:
            result = self._fetch_by_imdb_id(imdb_id, media_type="movie")
            if result:
                return result
        return self._fetch_exact(title, year_hint=year_hint, media_type="movie")

    def fetch_series(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Haal serie-data op via OMDb (?t=…&type=series).
        """
        if imdb_id:
            result = self._fetch_by_imdb_id(imdb_id, media_type="series")
            if result:
                return result
        return self._fetch_exact(title, year_hint=year_hint, media_type="series")

    def search_movies(self, title: str) -> List[Dict[str, Any]]:
        return self._search(title, media_type="movie")

    def search_series(self, title: str) -> List[Dict[str, Any]]:
        return self._search(title, media_type="series")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _cache_key(self, operation: str, params: Dict) -> str:
        parts = sorted((k, str(v)) for k, v in params.items() if k != "apikey")
        return f"omdb:{operation}:" + "|".join(f"{k}={v}" for k, v in parts)

    def _fetch_by_imdb_id(
        self,
        imdb_id: str,
        media_type: str = "movie",
    ) -> Optional[Dict[str, Any]]:
        """
        Haal data op via OMDb IMDb-ID-lookup (?i=<imdb_id>).

        Dit is betrouwbaarder dan titelzoeking bij accenten/speciale tekens.
        """
        if not self.api_key:
            log.debug("OMDb: geen api_key geconfigureerd")
            return None

        params: Dict[str, Any] = {"i": imdb_id, "apikey": self.api_key}
        cache_key = self._cache_key("imdb_id", params)

        if self._cache is not None and self._cache.is_negative(cache_key):
            log.debug("OMDb: negatief gecached voor imdb_id=%r", imdb_id)
            return None
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                log.debug("OMDb: cache-hit voor imdb_id=%r", imdb_id)
                return cached  # type: ignore[return-value]

        raw = self._http_get(params)
        if raw is None:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

        if raw.get("Response") != "True":
            log.debug("OMDb: Response!=True voor imdb_id=%r", imdb_id)
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

        # Gebruik het media_type uit de response als dat beschikbaar is
        raw_type = (raw.get("Type") or media_type).lower()
        result = self._normalize_item(raw, media_type=raw_type)
        if self._cache is not None:
            self._cache.set(cache_key, result)
        return result

    @staticmethod
    def _series_candidate_score(item: Dict[str, Any], title: str, year_hint: Optional[int]) -> int:
        score = 0
        item_title = _normalize_title_for_match(item.get("Title"))
        target_title = _normalize_title_for_match(title)
        if item_title and target_title:
            if item_title == target_title:
                score += 100
            elif item_title.startswith(target_title) or target_title.startswith(item_title):
                score += 80
            elif target_title in item_title or item_title in target_title:
                score += 60
        item_year = _parse_year(item.get("Year"))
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

    def _fetch_exact(
        self,
        title: str,
        year_hint: Optional[int],
        media_type: str,
    ) -> Optional[Dict[str, Any]]:
        if not self.api_key:
            log.debug("OMDb: geen api_key geconfigureerd")
            return None

        params: Dict[str, Any] = {"t": title, "type": media_type, "apikey": self.api_key}
        if year_hint:
            params["y"] = str(year_hint)

        cache_key = self._cache_key("exact", params)

        # Negatief gecachede resultaten meteen teruggeven
        if self._cache is not None and self._cache.is_negative(cache_key):
            log.debug("OMDb: negatief gecached voor title=%r media_type=%r", title, media_type)
            return None

        # Positief gecachede resultaten
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                log.debug("OMDb: cache-hit voor title=%r media_type=%r", title, media_type)
                return cached  # type: ignore[return-value]

        raw = self._http_get(params)
        if raw is None:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

        if raw.get("Response") != "True":
            log.debug("OMDb: Response!=True voor title=%r", title)
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return None

        result = self._normalize_item(raw, media_type=media_type)
        if media_type == "series":
            title_match_ok = (
                _normalize_title_for_match(result.get("title")) == _normalize_title_for_match(title)
            )
            year_match_ok = (
                year_hint is None
                or result.get("year") is None
                or abs(int(result.get("year")) - int(year_hint)) <= 1
            )
            if not title_match_ok or not year_match_ok:
                log.info(
                    "OMDb: exact series hit mismatch (title_ok=%s year_ok=%s), fallback naar search voor %r",
                    title_match_ok,
                    year_match_ok,
                    title,
                )
                candidates = self._search(title, media_type="series")
                if candidates:
                    best = sorted(
                        candidates,
                        key=lambda x: (
                            self._series_candidate_score(
                                {
                                    "Title": x.get("title"),
                                    "Year": x.get("year"),
                                },
                                title,
                                year_hint,
                            ),
                            x.get("year") or 0,
                        ),
                        reverse=True,
                    )[0]
                    best_imdb = best.get("imdb_id")
                    if best_imdb:
                        via_imdb = self._fetch_by_imdb_id(best_imdb, media_type="series")
                        if via_imdb:
                            if self._cache is not None:
                                self._cache.set(cache_key, via_imdb)
                            return via_imdb
        if self._cache is not None:
            self._cache.set(cache_key, result)
        return result

    def _search(self, title: str, media_type: str) -> List[Dict[str, Any]]:
        if not self.api_key:
            return []

        params: Dict[str, Any] = {"s": title, "type": media_type, "apikey": self.api_key}
        cache_key = self._cache_key("search", params)

        if self._cache is not None and self._cache.is_negative(cache_key):
            return []
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        raw = self._http_get(params)
        if raw is None or raw.get("Response") != "True":
            if self._cache is not None:
                self._cache.set_negative(cache_key)
            return []

        items = raw.get("Search") or []
        result = []
        for it in items:
            imdb_raw = it.get("imdbID")
            if not _is_valid_imdb_id(imdb_raw):
                continue
            result.append({
                "title": it.get("Title") or "",
                "year": _parse_year(it.get("Year")),
                "imdb_id": str(imdb_raw).strip().lower(),
                "media_type": (it.get("Type") or media_type).lower(),
            })
        if self._cache is not None:
            self._cache.set(cache_key, result)
        return result

    def _http_get(self, params: Dict) -> Optional[Dict]:
        if self._req is None:
            log.warning("OMDb: geen requester beschikbaar")
            return None
        try:
            resp = self._req.get(OMDB_BASE, params=params, timeout=20)
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            log.warning("OMDb HTTP-fout: %s", exc)
        return None

    # ------------------------------------------------------------------
    # Normalisatie
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_item(raw: Dict[str, Any], media_type: str = "movie") -> Dict[str, Any]:
        """Converteer een ruwe OMDb-response naar een genormaliseerd dict."""
        imdb_id = raw.get("imdbID", "")
        return {
            "title": raw.get("Title") or "",
            "year": _parse_year(raw.get("Year")),
            "imdb_id": imdb_id.lower() if _is_valid_imdb_id(imdb_id) else None,
            "overview": raw.get("Plot") or raw.get("plot") or "",
            "runtime": _parse_runtime(raw.get("Runtime")),
            "genres": _parse_list(raw.get("Genre")),
            "directors": _parse_list(raw.get("Director")),
            "writers": _parse_list(raw.get("Writer")),
            "cast": [
                {"name": n, "role": None}
                for n in _parse_list(raw.get("Actors"))
            ],
            "rating": _parse_rating(raw.get("imdbRating")),
            "votes": _parse_votes(raw.get("imdbVotes")),
            "media_type": media_type,
            "_raw": raw,  # bewaar origineel voor diagnostiek
        }
