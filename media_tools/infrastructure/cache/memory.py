"""Thread-veilige TTL-cache in het geheugen, met aparte geldigheid voor 'niet gevonden'.

- positieve items: ``ttl`` seconden (standaard 3600);
- negatieve items ('niet gevonden'): ``negative_ttl`` seconden (standaard 300);
- maximaal ``max_entries`` items; bij een volle cache gaat het langst niet gebruikte item eruit.

Idee (TTL plus aparte negatieve cache) uit de oude ``cache.py``; de code is nieuw.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from media_tools.application.ports.cache_store import MISSING, CacheStats

DEFAULT_TTL = 3600
DEFAULT_NEGATIVE_TTL = 300
DEFAULT_MAX_ENTRIES = 2000


class MemoryTTLCache:
    def __init__(
        self,
        ttl: float = DEFAULT_TTL,
        negative_ttl: float = DEFAULT_NEGATIVE_TTL,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl = ttl
        self.negative_ttl = negative_ttl
        self.max_entries = max(1, max_entries)
        self._clock = clock
        self._items: OrderedDict[tuple, tuple[float, Any, bool]] = OrderedDict()  # sleutel -> (verloopt, waarde, negatief)
        self._lock = threading.Lock()
        self.stats = CacheStats()

    def get(self, key: tuple) -> Any:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.stats.misses += 1
                return MISSING
            expires, value, negative = item
            if self._clock() >= expires:
                del self._items[key]
                self.stats.expired += 1
                self.stats.misses += 1
                return MISSING
            self._items.move_to_end(key)
            if negative:
                self.stats.negative_hits += 1
            else:
                self.stats.hits += 1
            return value

    def put(self, key: tuple, value: Any, *, negative: bool = False) -> None:
        ttl = self.negative_ttl if negative else self.ttl
        if ttl <= 0:
            return
        with self._lock:
            self._items[key] = (self._clock() + ttl, value, negative)
            self._items.move_to_end(key)
            if negative:
                self.stats.stored_negative += 1
            else:
                self.stats.stored += 1
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)
                self.stats.evictions += 1

    def invalidate(self, prefix: tuple = ()) -> int:
        with self._lock:
            doomed = [k for k in self._items if k[: len(prefix)] == prefix]
            for k in doomed:
                del self._items[k]
            self.stats.invalidations += len(doomed)
            return len(doomed)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
