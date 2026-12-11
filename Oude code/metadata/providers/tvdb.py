"""
TVDB provider-adapter.

Wikkelt de bestaande TVDB-aanroepen en normaliseert de responses naar
de gestandaardiseerde metadata-modellen.

Opmerking: de aanwezige TVDBClient in de hoofdapplicatie wordt hier
als backend hergebruikt.  Via dependency injection kan een eigen of
gemockte TVDBClient worden meegegeven voor tests.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_year(val: Any, fallback: Optional[int] = None) -> Optional[int]:
    if not val:
        return fallback
    try:
        return int(str(val)[:4])
    except Exception:
        return fallback


def _norm_date(v: Any) -> Optional[str]:
    if not v:
        return None
    s = str(v).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else (s[:10] if len(s) >= 10 else None)


def _to_list(val: Any) -> List[str]:
    if not val:
        return []
    if isinstance(val, (list, tuple)):
        return [str(x).strip() for x in val if x]
    if isinstance(val, str):
        return [s.strip() for s in val.split(",") if s.strip()]
    return []


# ---------------------------------------------------------------------------
# TVDBProvider
# ---------------------------------------------------------------------------

class TVDBProvider:
    """
    Dunne provider-laag boven de TVDB API (v4).

    Parameters
    ----------
    tvdb_client:
        Een instantie van TVDBClient (of een compatibele mock).
    cache:
        Optionele TTLCache-instantie voor resultaten op hoog niveau
        (series-info, seizoenen, afleveringen).
    """

    def __init__(
        self,
        tvdb_client: Any,          # TVDBClient
        cache: Any = None,         # TTLCache (optioneel)
    ):
        self._client = tvdb_client
        self._cache = cache

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def find_series_id_by_imdb(self, imdb_tt: str) -> Optional[int]:
        """Zoek de TVDB series-ID op via een IMDb-tt-code."""
        if not self._client:
            return None
        cache_key = f"tvdb:imdb2series:{imdb_tt}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            sid = self._client.search_series_by_imdb(imdb_tt)
        except Exception as exc:
            log.warning("TVDB: search_series_by_imdb fout: %s", exc)
            sid = None

        if sid:
            if self._cache is not None:
                self._cache.set(cache_key, sid)
        else:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
        return sid

    def find_series_id_by_name(self, title: str) -> Optional[int]:
        """Zoek de TVDB series-ID op via serietnaam (titelgebaseerde fallback)."""
        if not self._client:
            return None
        cache_key = f"tvdb:name2series:{title.lower()}:year=None:imdb=None"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            sid = self._client.search_series_by_name(title)
        except AttributeError:
            # TVDBClient heeft search_series_by_name niet – overgeslagen
            log.debug("TVDB: search_series_by_name niet beschikbaar op client")
            sid = None
        except Exception as exc:
            log.warning("TVDB: search_series_by_name fout: %s", exc)
            sid = None

        if sid:
            if self._cache is not None:
                self._cache.set(cache_key, sid)
        else:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
        return sid

    def find_series_id_by_name_advanced(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[int]:
        """Zoek de TVDB series-ID op via naam, met optionele jaar/IMDb-hints."""
        if not self._client:
            return None
        cache_key = f"tvdb:name2series:{title.lower()}:year={year_hint}:imdb={imdb_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            sid = self._client.search_series_by_name(title, year_hint=year_hint, imdb_id=imdb_id)
        except TypeError:
            # Compatibiliteit met oudere client-signature zonder kwargs.
            sid = self._client.search_series_by_name(title)
        except AttributeError:
            # TVDBClient heeft search_series_by_name niet – overgeslagen
            log.debug("TVDB: search_series_by_name niet beschikbaar op client")
            sid = None
        except Exception as exc:
            log.warning("TVDB: search_series_by_name fout: %s", exc)
            sid = None

        if sid:
            if self._cache is not None:
                self._cache.set(cache_key, sid)
        else:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
        return sid


    def fetch_seasons_map(
        self,
        series_id: int,
        season_type: str = "official",
    ) -> Dict[int, int]:
        """
        Geef een dict {seizoen_nummer: tvdb_seizoen_id} terug.
        """
        if not self._client:
            return {}
        cache_key = f"tvdb:seasons_map:{series_id}:{season_type}"
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            mapping = self._client.fetch_seasons_map(series_id, season_type=season_type)
        except Exception as exc:
            log.warning("TVDB: fetch_seasons_map fout: %s", exc)
            mapping = {}

        if mapping and self._cache is not None:
            self._cache.set(cache_key, mapping)
        return mapping

    def fetch_season_info(self, tvdb_season_id: int) -> Optional[Dict[str, Any]]:
        """Haal info op voor één seizoen."""
        if not self._client:
            return None
        cache_key = f"tvdb:season_info:{tvdb_season_id}"
        if self._cache is not None:
            if self._cache.is_negative(cache_key):
                return None
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            info = self._client.fetch_season_info(tvdb_season_id)
        except Exception as exc:
            log.warning("TVDB: fetch_season_info fout: %s", exc)
            info = None

        if info:
            if self._cache is not None:
                self._cache.set(cache_key, info)
        else:
            if self._cache is not None:
                self._cache.set_negative(cache_key)
        return info

    def fetch_episodes(
        self,
        tvdb_season_id: int,
        expected_season_num: Optional[int] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Geef een dict {ep_nummer: episode_dict} terug.
        Elk episode_dict bevat genormaliseerde velden.
        """
        if not self._client:
            return {}
        cache_key = f"tvdb:episodes:{tvdb_season_id}:{expected_season_num}"
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached  # type: ignore[return-value]

        try:
            raw = self._client.search_episodes_by_season(
                tvdb_season_id,
                expected_season_num=expected_season_num,
            )
        except Exception as exc:
            log.warning("TVDB: search_episodes_by_season fout: %s", exc)
            raw = {}

        normalized: Dict[int, Dict[str, Any]] = {
            ep_num: self._normalize_episode(ep_data)
            for ep_num, ep_data in (raw or {}).items()
        }

        if normalized and self._cache is not None:
            self._cache.set(cache_key, normalized)
        return normalized

    # ------------------------------------------------------------------
    # Normalisatie
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_episode(raw: Dict[str, Any]) -> Dict[str, Any]:
        """Converteer een ruwe TVDB-episode dict naar een genormaliseerd dict."""
        airdate = _norm_date(
            raw.get("airdate") or raw.get("firstAired") or raw.get("aired")
        )
        runtime_val: Optional[int] = None
        try:
            rv = raw.get("runtime")
            if rv is not None:
                runtime_val = int(rv)
        except Exception:
            runtime_val = None

        return {
            "title": raw.get("title"),
            "overview": raw.get("overview"),
            "airdate": airdate,
            "runtime": runtime_val,
            "tvdb_episode_id": raw.get("tvdbs_id") or raw.get("id"),
            "directors": _to_list(raw.get("directors")),
            "writers": _to_list(raw.get("writers")),
            "genres": _to_list(raw.get("genres")),
            "cast": _normalize_cast(raw.get("cast")),
            "_raw": raw,
        }


def _normalize_cast(cast_raw: Any) -> List[Dict[str, str]]:
    if not cast_raw:
        return []
    result: List[Dict[str, str]] = []
    if isinstance(cast_raw, list):
        for ent in cast_raw:
            if isinstance(ent, dict):
                name = (
                    ent.get("name")
                    or ent.get("actor")
                    or ent.get("person")
                    or ent.get("fullName")
                    or ""
                )
                role = (
                    ent.get("role")
                    or ent.get("character")
                    or ent.get("characterName")
                    or ent.get("as")
                    or ""
                )
                if name:
                    result.append({"name": str(name).strip(), "role": str(role).strip()})
            elif isinstance(ent, str) and ent.strip():
                result.append({"name": ent.strip(), "role": ""})
    elif isinstance(cast_raw, str) and cast_raw.strip():
        for n in cast_raw.split(","):
            n = n.strip()
            if n:
                result.append({"name": n, "role": ""})
    return result
