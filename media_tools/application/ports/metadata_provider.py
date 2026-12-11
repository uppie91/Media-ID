"""Contract waaraan elke metadata-provider moet voldoen.

Regels voor implementaties:
- een methode gooit nooit een exception naar de aanroeper, maar geeft altijd een ``LookupResult``;
- zonder sleutel wordt ``NOT_CONFIGURED`` teruggegeven zonder netwerkverkeer;
- vragen die de provider niet kan beantwoorden geven ``UNSUPPORTED``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from media_tools.domain.models import (
    CancelToken,
    Candidate,
    EpisodeRecord,
    LookupResult,
    MediaKind,
    MovieRecord,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
    SeriesRecord,
)


@runtime_checkable
class MetadataProvider(Protocol):
    name: ProviderName

    @property
    def configured(self) -> bool: ...

    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        """Controleer of de provider bereikbaar is en de sleutel werkt."""
        ...

    def search(
        self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None
    ) -> LookupResult[tuple[Candidate, ...]]: ...

    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[MovieRecord]: ...

    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[SeriesRecord]: ...

    def get_seasons(
        self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None
    ) -> LookupResult[tuple[SeasonRecord, ...]]: ...

    def get_episodes(
        self,
        ids: ProviderIds,
        season: int,
        order: SeasonOrder = SeasonOrder.OFFICIAL,
        *,
        cancel: CancelToken | None = None,
    ) -> LookupResult[tuple[EpisodeRecord, ...]]: ...
