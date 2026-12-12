"""Contract voor de opslag achter de providercache.

De cache zelf (welke resultaten, welke sleutels, hoe lang) staat in
``infrastructure/cache/caching_provider.py``; dit contract beschrijft alleen de opslag.
Nu is dat een geheugencache per proces (``MemoryTTLCache``). Een andere opslag, bijvoorbeeld
op schijf of één cache die een hele GUI-sessie meegaat, hoeft alleen dit contract te volgen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

MISSING = object()  # niet in de cache (of verlopen)


@dataclass
class CacheStats:
    hits: int = 0
    negative_hits: int = 0  # 'niet gevonden' uit de cache
    misses: int = 0
    expired: int = 0
    evictions: int = 0  # verwijderd omdat de cache vol was
    invalidations: int = 0
    stored: int = 0
    stored_negative: int = 0

    @property
    def lookups(self) -> int:
        return self.hits + self.negative_hits + self.misses


@runtime_checkable
class CacheStore(Protocol):
    stats: CacheStats

    def get(self, key: tuple) -> Any:
        """De opgeslagen waarde, of ``MISSING``."""
        ...

    def put(self, key: tuple, value: Any, *, negative: bool = False) -> None:
        """Bewaar ``value``; ``negative`` = 'niet gevonden' (kortere geldigheid)."""
        ...

    def invalidate(self, prefix: tuple = ()) -> int:
        """Verwijder alle items waarvan de sleutel met ``prefix`` begint (leeg = alles)."""
        ...

    def __len__(self) -> int: ...
