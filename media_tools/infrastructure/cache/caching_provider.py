"""Provider met cache: een laagje om een bestaande provider dat hetzelfde contract volgt.

Wat wordt gecachet (spec §3.9.8):

- alleen ``FOUND`` (positief) en ``NOT_FOUND`` (negatief, kortere geldigheid);
- nooit: geannuleerd, geen sleutel, sleutel geweigerd, limiet bereikt, netwerkfout,
  onverwacht antwoord, ongeldige invoer of 'n.v.t.'. Een tijdelijke fout of een
  configuratiefout blijft dus nooit in de cache hangen;
- ``check()`` (providerstatus) gaat altijd live.

De sleutel bevat de provider, een vingerafdruk van de providerinstellingen (een hash, nooit
de sleutel zelf), de methode, het mediatype, de genormaliseerde titel, het jaar, alle ID's,
het seizoen en de seizoensvolgorde. Een andere API-sleutel geeft dus andere cachesleutels.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Any

from media_tools.application.ports.cache_store import MISSING, CacheStore
from media_tools.domain.models import (
    CancelToken,
    LookupResult,
    LookupStatus,
    MediaKind,
    ProviderIds,
    SeasonOrder,
)

EXTRA_CACHED = ("get_specials",)  # provider-specifieke opvragingen buiten het contract (TVMaze)


def fingerprint(*values: str | None) -> str:
    """Korte hash van instellingen (zoals API-sleutels); de waarden zelf komen nergens in de cache."""
    digest = hashlib.sha256("\x1f".join(v or "" for v in values).encode("utf-8")).hexdigest()
    return digest[:12]


def normalize_title(title: str) -> str:
    return " ".join(title.casefold().split())


def _ids_key(ids: ProviderIds) -> tuple:
    return (ids.imdb, ids.tmdb, ids.tvdb, ids.tvmaze)


class CachingProvider:
    def __init__(self, inner: Any, cache: CacheStore, settings_fingerprint: str = ""):
        self._inner = inner
        self._cache = cache
        self._fp = settings_fingerprint
        self.name = inner.name

    @property
    def configured(self) -> bool:
        return self._inner.configured

    @property
    def inner(self) -> Any:
        return self._inner

    def _cached(self, key: tuple, call) -> LookupResult:
        full_key = (self.name.value, self._fp, *key)
        hit = self._cache.get(full_key)
        if hit is not MISSING:
            return hit
        result = call()
        if result.status is LookupStatus.FOUND:
            self._cache.put(full_key, replace(result, attempts=0, retries=0))
        elif result.status is LookupStatus.NOT_FOUND:
            self._cache.put(full_key, replace(result, attempts=0, retries=0), negative=True)
        return result

    def invalidate(self) -> int:
        """Vergeet alles van deze provider (bijv. na een sleutelwissel in de GUI)."""
        return self._cache.invalidate((self.name.value,))

    # --- contract ---------------------------------------------------------------------

    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        return self._inner.check(cancel=cancel)

    def search(self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None):
        key = ("search", kind.value, normalize_title(title), year)
        return self._cached(key, lambda: self._inner.search(kind, title, year, cancel=cancel))

    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None):
        return self._cached(("movie", _ids_key(ids)), lambda: self._inner.get_movie(ids, cancel=cancel))

    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None):
        return self._cached(("series", _ids_key(ids)), lambda: self._inner.get_series(ids, cancel=cancel))

    def get_seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None):
        key = ("seasons", _ids_key(ids), order.value)
        return self._cached(key, lambda: self._inner.get_seasons(ids, order, cancel=cancel))

    def get_episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None):
        key = ("episodes", _ids_key(ids), season, order.value)
        return self._cached(key, lambda: self._inner.get_episodes(ids, season, order, cancel=cancel))

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name in EXTRA_CACHED and callable(attr):
            def cached(ids: ProviderIds, *, cancel: CancelToken | None = None):
                return self._cached((name, _ids_key(ids)), lambda: attr(ids, cancel=cancel))
            return cached
        return attr
