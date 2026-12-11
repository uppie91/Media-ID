"""
TTL-cache met ondersteuning voor negative caching.

Gebruik::

    cache = TTLCache(ttl=3600, negative_ttl=300)

    cache.set("key", value)           # positief resultaat
    cache.set_negative("key")         # negatief resultaat (niet gevonden)

    entry = cache.get("key")          # None indien verlopen of afwezig
    if cache.is_negative("key"):      # True bij negatief gecached resultaat
        ...

    cache.clear_expired()             # verwijder verlopen items
"""

from __future__ import annotations

import logging
import time
from threading import Lock
from typing import Any, Dict, Generic, Optional, Tuple, TypeVar

log = logging.getLogger(__name__)

V = TypeVar("V")

_NEGATIVE_SENTINEL = object()  # intern signaal voor negatief gecachede items


class TTLCache(Generic[V]):
    """
    Thread-safe in-memory cache met:
    - Instelbare TTL voor positieve resultaten.
    - Aparte (kortere) TTL voor negatieve resultaten (niet gevonden / lege response).
    - Optionele maximale capaciteit (LRU-achtig eviction op basis van oudste ts).
    """

    def __init__(
        self,
        ttl: float = 3600.0,
        negative_ttl: float = 300.0,
        max_entries: int = 2000,
    ):
        self._ttl = float(ttl)
        self._negative_ttl = float(negative_ttl)
        self._max_entries = max_entries
        self._store: Dict[str, Tuple[Any, float]] = {}  # key -> (value, expires_at)
        self._lock = Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, key: str) -> Optional[V]:
        """
        Geef de gecachede waarde terug of *None* als de key onbekend
        of verlopen is.  Negatief gecachede waarden geven ook *None*.
        """
        with self._lock:
            entry = self._store.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if time.monotonic() > expires_at:
            with self._lock:
                self._store.pop(key, None)
            return None
        if value is _NEGATIVE_SENTINEL:
            return None
        return value  # type: ignore[return-value]

    def set(self, key: str, value: V) -> None:
        """Sla een positief resultaat op."""
        expires_at = time.monotonic() + self._ttl
        with self._lock:
            self._store[key] = (value, expires_at)
            self._evict_if_needed()
        log.debug("cache SET key=%r ttl=%.0fs", key, self._ttl)

    def set_negative(self, key: str) -> None:
        """Sla een negatief resultaat op (niet gevonden / lege response)."""
        expires_at = time.monotonic() + self._negative_ttl
        with self._lock:
            self._store[key] = (_NEGATIVE_SENTINEL, expires_at)
            self._evict_if_needed()
        log.debug("cache SET_NEGATIVE key=%r neg_ttl=%.0fs", key, self._negative_ttl)

    def is_negative(self, key: str) -> bool:
        """
        Geeft *True* terug als de key negatief gecached is EN nog geldig.
        """
        with self._lock:
            entry = self._store.get(key)
        if entry is None:
            return False
        value, expires_at = entry
        if time.monotonic() > expires_at:
            with self._lock:
                self._store.pop(key, None)
            return False
        return value is _NEGATIVE_SENTINEL

    def has(self, key: str) -> bool:
        """True als de key aanwezig en nog geldig is (positief of negatief)."""
        with self._lock:
            entry = self._store.get(key)
        if entry is None:
            return False
        _, expires_at = entry
        if time.monotonic() > expires_at:
            with self._lock:
                self._store.pop(key, None)
            return False
        return True

    def invalidate(self, key: str) -> None:
        """Verwijder een specifieke key onmiddellijk."""
        with self._lock:
            self._store.pop(key, None)

    def clear_expired(self) -> int:
        """Verwijder alle verlopen items; geeft het aantal verwijderde items terug."""
        now = time.monotonic()
        with self._lock:
            expired = [k for k, (_, exp) in self._store.items() if now > exp]
            for k in expired:
                del self._store[k]
        return len(expired)

    def clear(self) -> None:
        """Verwijder alle items."""
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        return len(self._store)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _evict_if_needed(self) -> None:
        """Verwijder de oudste items als de capaciteit overschreden is."""
        if len(self._store) <= self._max_entries:
            return
        overshoot = len(self._store) - self._max_entries
        # Sorteer op expires_at en verwijder de soonest-to-expire (= oudste)
        sorted_keys = sorted(self._store, key=lambda k: self._store[k][1])
        for k in sorted_keys[:overshoot]:
            del self._store[k]
        log.debug("cache evicted %d items", overshoot)
