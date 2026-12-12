"""Seizoensniveau: per seizoen van een serie de ID's bij elke provider.

Uitgangspunten:

- Seizoen 0 is altijd *specials* (bijv. de kerstafleveringen van Doctor Who); alle andere
  nummers zijn reguliere seizoenen.
- De serie-ID's worden vooraf bepaald (zie ``IdentificationService``); deze service kiest
  nooit zelf een andere serie.
- TVDB is primair voor seizoensstructuur en kent de volgorden ``official``, ``dvd`` en
  ``absolute``. Er wordt nooit stilzwijgend naar een andere volgorde uitgeweken: als het
  seizoen alleen in een andere volgorde bestaat, staat dat als notitie in de uitkomst.
- Komt een seizoennummer meer dan eens voor binnen één volgorde, dan is het seizoen niet
  eenduidig: er wordt geen ID gekozen en de kandidaten worden teruggegeven.
- TMDb en TVMaze kennen alleen de uitzendvolgorde; OMDb kent geen seizoen-ID's en geen
  specials en wordt alleen gebruikt om te zien of het seizoen bestaat.
- TVMaze is controle en terugval: een eigen seizoen-ID per seizoen, en het aantal
  afleveringen wordt vergeleken met TVDB en TMDb. TVMaze kent geen seizoen 0.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.domain.merge import SeasonMeta, merge_season
from media_tools.domain.models import (
    CancelToken,
    LookupResult,
    LookupStatus,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
)

SPECIALS = 0

# providers zonder seizoen 0: daar is 'ontbreekt' bij specials geen afwijking
NO_SPECIALS = {
    ProviderName.OMDB: "OMDb kent geen specials (seizoen 0)",
    ProviderName.TVMAZE: "TVMaze kent geen seizoen 0 (specials staan daar binnen de gewone seizoenen)",
}


def season_kind(number: int) -> str:
    """``specials`` voor seizoen 0, anders ``regulier``."""
    return "specials" if number == SPECIALS else "regulier"


@dataclass(frozen=True)
class SeasonIdentification:
    """Uitkomst voor één seizoen. ``ids`` bevat alleen eenduidige seizoen-ID's per provider."""

    number: int
    kind: str
    order: SeasonOrder
    series_ids: ProviderIds
    status: LookupStatus
    ids: dict[ProviderName, int] = field(default_factory=dict)
    records: dict[ProviderName, SeasonRecord] = field(default_factory=dict)
    exists_at: dict[ProviderName, bool | None] = field(default_factory=dict)  # None = onbekend/n.v.t.
    episode_counts: dict[ProviderName, int] = field(default_factory=dict)
    options: tuple[SeasonRecord, ...] = ()  # bij dubbele seizoennummers: alle kandidaten
    available: tuple[int, ...] = ()  # seizoennummers die wel bekend zijn
    results: dict[ProviderName, LookupResult] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    meta: SeasonMeta | None = None  # samengevoegd (naam, jaar, aantal afleveringen) met conflicten

    @property
    def ambiguous(self) -> bool:
        return bool(self.options)


@dataclass(frozen=True)
class SeasonRow:
    number: int
    kind: str
    by_provider: dict[ProviderName, tuple[SeasonRecord, ...]]

    def missing_at(self, providers) -> list[ProviderName]:
        return [p for p in providers if not self.by_provider.get(p) and not (self.number == SPECIALS and p in NO_SPECIALS)]


@dataclass(frozen=True)
class SeasonOverview:
    order: SeasonOrder
    series_ids: ProviderIds
    rows: tuple[SeasonRow, ...]
    results: dict[ProviderName, LookupResult]
    notes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def usable(self) -> list[ProviderName]:
        return [p for p, r in self.results.items() if r.ok]


def _by_number(seasons: tuple[SeasonRecord, ...]) -> dict[int, tuple[SeasonRecord, ...]]:
    grouped: dict[int, list[SeasonRecord]] = {}
    for s in seasons:
        grouped.setdefault(s.number, []).append(s)
    return {n: tuple(v) for n, v in grouped.items()}


class SeasonService:
    def __init__(self, queries: MetadataQueryService):
        self._q = queries

    def _results(self, ids: ProviderIds, order: SeasonOrder, cancel) -> dict[ProviderName, LookupResult]:
        results = dict(self._q.seasons(ids, order, None, cancel))
        if order is not SeasonOrder.OFFICIAL:
            # TMDb/OMDb/TVMaze kennen alleen de uitzendvolgorde; niet meenemen in een vergelijking
            for provider, result in list(results.items()):
                if result.status is LookupStatus.UNSUPPORTED:
                    del results[provider]
        return results

    def overview(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, cancel: CancelToken | None = None) -> SeasonOverview:
        """Alle seizoenen van een serie naast elkaar, per seizoennummer."""
        results = self._results(ids, order, cancel)
        grouped = {p: _by_number(r.value) for p, r in results.items() if r.ok}
        numbers = sorted(set().union(*grouped.values())) if grouped else []
        rows = tuple(
            SeasonRow(n, season_kind(n), {p: g.get(n, ()) for p, g in grouped.items()}) for n in numbers
        )
        notes, warnings = [], []
        for row in rows:
            for p, recs in row.by_provider.items():
                if len(recs) > 1:
                    warnings.append(f"{p.value}: seizoen {row.number} komt {len(recs)} keer voor ({order.value}); niet eenduidig")
        warnings.extend(_year_warnings(rows))
        for row in rows:
            counts = {p: recs[0].episode_count for p, recs in row.by_provider.items() if len(recs) == 1 and recs[0].episode_count}
            if len(set(counts.values())) > 1:
                warnings.append(f"seizoen {row.number}: aantal afleveringen verschilt ({_counts_text(counts)})")
        if ProviderName.OMDB in grouped:
            notes.append("OMDb geeft alleen het aantal seizoenen (geen seizoen-ID's, geen specials)")
        return SeasonOverview(order, ids, rows, results, tuple(notes), tuple(warnings))

    def season(
        self, ids: ProviderIds, number: int, order: SeasonOrder = SeasonOrder.OFFICIAL, cancel: CancelToken | None = None
    ) -> SeasonIdentification:
        """Zoek seizoen ``number`` (0 = specials) en geef per provider het seizoen-ID."""
        kind = season_kind(number)
        if number < 0:
            return SeasonIdentification(number, kind, order, ids, LookupStatus.INVALID_INPUT, notes=("Seizoennummer moet 0 of hoger zijn",))
        results = self._results(ids, order, cancel)
        found_ids: dict[ProviderName, int] = {}
        records: dict[ProviderName, SeasonRecord] = {}
        exists: dict[ProviderName, bool | None] = {}
        options: tuple[SeasonRecord, ...] = ()
        available: set[int] = set()
        notes: list[str] = []
        warnings: list[str] = []

        for provider, result in results.items():
            if not result.ok:
                exists[provider] = None
                continue
            matches = tuple(s for s in result.value if s.number == number)
            available.update(s.number for s in result.value)
            if provider in NO_SPECIALS and number == SPECIALS:
                exists[provider] = None
                notes.append(NO_SPECIALS[provider])
                continue
            exists[provider] = bool(matches)
            if not matches:
                continue
            if len(matches) > 1:
                options = matches
                warnings.append(
                    f"{provider.value}: seizoen {number} komt {len(matches)} keer voor in volgorde '{order.value}' "
                    f"(ID's {', '.join(str(m.provider_season_id) for m in matches)}); geen ID gekozen"
                )
                continue
            records[provider] = matches[0]
            if matches[0].provider_season_id is not None:
                found_ids[provider] = matches[0].provider_season_id

        counts = {p: r.episode_count for p, r in records.items() if r.episode_count}
        if ProviderName.TVDB in records and len(records) > 1:
            # TVDB geeft het aantal niet bij de seizoenen; tel de afleveringen van dit seizoen
            eps = self._q.episodes(ids, number, order, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
            if eps is not None and eps.ok:
                counts[ProviderName.TVDB] = len(eps.value)
        if len(set(counts.values())) > 1:
            warnings.append(f"aantal afleveringen verschilt: {_counts_text(counts)}")
        if ProviderName.TVDB in results and ProviderName.TVDB not in found_ids and ProviderName.TVMAZE in found_ids:
            notes.append("Geen eenduidig TVDB-seizoen-ID; het TVMaze-seizoen-ID is beschikbaar als terugval")

        tvdb = results.get(ProviderName.TVDB)
        if tvdb is not None and exists.get(ProviderName.TVDB) is False:
            elsewhere = self._other_orders(ids, number, order, cancel)
            if elsewhere:
                notes.append(
                    f"TVDB heeft seizoen {number} niet in volgorde '{order.value}', wel in: {', '.join(elsewhere)}"
                    " (niet automatisch overgenomen: de nummering verschilt per volgorde)"
                )

        present = [p for p, e in exists.items() if e]
        absent = [p for p, e in exists.items() if e is False]
        if present and absent:
            warnings.append(f"seizoen {number} ontbreekt bij {', '.join(p.value for p in absent)}")
        years = {p: r.year for p, r in records.items() if r.year}
        if years and max(years.values()) - min(years.values()) > 1:
            warnings.append("jaar verschilt: " + ", ".join(f"{p.value} {y}" for p, y in years.items()))

        status = LookupStatus.FOUND if present else _failure_status(results)
        if not present and available:
            notes.append(f"Bekende seizoenen: {', '.join(str(n) for n in sorted(available))}")
        return SeasonIdentification(
            number, kind, order, ids, status, found_ids, records, exists, counts, options,
            tuple(sorted(available)), results, tuple(notes), tuple(warnings),
            merge_season(number, records, counts) if records else None,
        )

    def _other_orders(self, ids: ProviderIds, number: int, order: SeasonOrder, cancel) -> list[str]:
        found = []
        for other in SeasonOrder:
            if other is order:
                continue
            result = self._q.seasons(ids, other, [ProviderName.TVDB], cancel).get(ProviderName.TVDB)
            if result is not None and result.ok and any(s.number == number for s in result.value):
                found.append(other.value)
        return found


def _counts_text(counts: Mapping[ProviderName, int]) -> str:
    order = [ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE, ProviderName.OMDB]
    return ", ".join(f"{p.value} {counts[p]}" for p in order if p in counts)


def _failure_status(results: Mapping[ProviderName, LookupResult]) -> LookupStatus:
    if any(r.ok for r in results.values()):
        return LookupStatus.NOT_FOUND
    for status in (LookupStatus.AUTH_FAILED, LookupStatus.RATE_LIMITED, LookupStatus.UNAVAILABLE, LookupStatus.NOT_CONFIGURED):
        if any(r.status is status for r in results.values()):
            return status
    return LookupStatus.NOT_FOUND


def _year_warnings(rows: tuple[SeasonRow, ...]):
    for row in rows:
        years = {p: recs[0].year for p, recs in row.by_provider.items() if len(recs) == 1 and recs[0].year}
        if years and max(years.values()) - min(years.values()) > 1:
            yield f"seizoen {row.number}: jaar verschilt (" + ", ".join(f"{p.value} {y}" for p, y in years.items()) + ")"
