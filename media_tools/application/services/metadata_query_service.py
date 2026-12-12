"""Vraagt dezelfde vraag aan meerdere providers en geeft per provider het resultaat terug.

Samenvoegen van resultaten (prioriteiten, conflicten) gebeurt in ``domain/merge.py``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from media_tools.application.ports.cache_store import CacheStore
from media_tools.application.ports.metadata_provider import MetadataProvider
from media_tools.domain.models import (
    CancelToken,
    LookupResult,
    LookupStatus,
    MediaKind,
    ProviderIds,
    ProviderName,
    SeasonOrder,
)


class MetadataQueryService:
    def __init__(self, providers: Iterable[MetadataProvider], cache: CacheStore | None = None):
        self._providers: dict[ProviderName, MetadataProvider] = {p.name: p for p in providers}
        self.cache = cache  # alleen voor statistiek; het cachen zelf zit om de providers heen

    @property
    def providers(self) -> tuple[ProviderName, ...]:
        return tuple(self._providers)

    def provider(self, name: ProviderName) -> MetadataProvider | None:
        """De provider zelf, voor diagnostiek die buiten het gemeenschappelijke contract valt."""
        return self._providers.get(name)

    def _select(self, only: Sequence[ProviderName] | None) -> list[MetadataProvider]:
        if not only:
            return list(self._providers.values())
        return [self._providers[n] for n in only if n in self._providers]

    def _run(self, only, cancel, call) -> dict[ProviderName, LookupResult]:
        results: dict[ProviderName, LookupResult] = {}
        for provider in self._select(only):
            if cancel is not None and cancel.cancelled:
                results[provider.name] = LookupResult(provider.name, LookupStatus.CANCELLED, message="Geannuleerd")
                continue
            results[provider.name] = call(provider)
        return results

    def status(self, only=None, cancel: CancelToken | None = None):
        return self._run(only, cancel, lambda p: p.check(cancel=cancel))

    def search(self, kind: MediaKind, title: str, year: int | None = None, only=None, cancel=None):
        return self._run(only, cancel, lambda p: p.search(kind, title, year, cancel=cancel))

    def movie(self, ids: ProviderIds, only=None, cancel=None):
        return self._run(only, cancel, lambda p: p.get_movie(ids, cancel=cancel))

    def series(self, ids: ProviderIds, only=None, cancel=None):
        return self._run(only, cancel, lambda p: p.get_series(ids, cancel=cancel))

    def seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, only=None, cancel=None):
        return self._run(only, cancel, lambda p: p.get_seasons(ids, order, cancel=cancel))

    def episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, only=None, cancel=None):
        return self._run(only, cancel, lambda p: p.get_episodes(ids, season, order, cancel=cancel))
