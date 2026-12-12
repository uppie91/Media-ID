"""Samenvoegen van providergegevens per veld, met registratie van conflicten (spec §3.9.6).

Pure functies: geen netwerk, geen bestandssysteem. Per veld wordt de waarde gekozen van de
eerste provider in de prioriteitsvolgorde (``priorities.py``) die een waarde levert. Leveren
andere providers een *semantisch* andere waarde, dan komt er een ``ConflictRecord`` bij met
alle waarden, de gekozen bron en de reden. Er wordt nooit iets weggegooid: de waarden van
alle bronnen blijven in het conflict zichtbaar.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any

from media_tools.domain.models import (
    EpisodeRecord,
    MovieRecord,
    ProviderIds,
    ProviderName,
    SeasonRecord,
    SeriesRecord,
)
from media_tools.domain.priorities import (
    EPISODE_FIELDS,
    MOVIE_FIELDS,
    SEASON_FIELDS,
    SERIES_FIELDS,
    FieldRule,
    Kind,
)
from media_tools.domain.titles import titles_match

RUNTIME_TOLERANCE = 5  # minuten verschil dat nog als gelijk geldt
DATE_TOLERANCE = 1  # dagen; 1 dag verschil is meestal alleen de tijdzone


class Severity(str, Enum):
    SMALL = "klein"  # alleen signaleren (bijv. 1 jaar verschil)
    CONFLICT = "conflict"  # echte afwijking: controleren
    SERIOUS = "ernstig"  # andere ID's: mogelijk een verkeerde koppeling


@dataclass(frozen=True)
class ConflictRecord:
    """Eén veld waarvoor providers verschillende waarden leveren."""

    field: str
    chosen: Any
    source: ProviderName
    values: dict[ProviderName, Any]  # alle providers die een waarde leverden, ook de gekozen
    severity: Severity
    reason: str

    def describe(self) -> str:
        parts = [f"{p.value} {_text(v)}" + (" (gekozen)" if p is self.source else "") for p, v in self.values.items()]
        return f"{self.field}: " + ", ".join(parts) + f" [{self.severity.value}]"


@dataclass(frozen=True)
class Merged:
    """Uitkomst van het samenvoegen van één set records."""

    values: dict[str, Any]
    sources: dict[str, ProviderName]
    conflicts: tuple[ConflictRecord, ...]
    missing: tuple[str, ...]


def _text(value: Any) -> str:
    if isinstance(value, tuple):
        return ", ".join(str(v) for v in value)
    return repr(value) if isinstance(value, str) else str(value)


def normalize(value: Any) -> Any:
    """Lege waarden worden ``None``; tekst wordt getrimd."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, (tuple, list)):
        items = tuple(v for v in (normalize(v) for v in value) if v is not None)
        return items or None
    return value


def _days(a: str, b: str) -> int | None:
    try:
        return abs((date.fromisoformat(str(a)[:10]) - date.fromisoformat(str(b)[:10])).days)
    except ValueError:
        return None


def difference(kind: Kind, a: Any, b: Any) -> Severity | None:
    """Hoe ernstig ``b`` afwijkt van ``a``; ``None`` als ze semantisch gelijk zijn of niet vergeleken worden."""
    if kind in (Kind.TEXT, Kind.LIST, Kind.RATING):
        return None  # verschillen altijd (andere bewoording/schaal): wel kiezen, niet melden
    if kind is Kind.TITLE:
        return None if titles_match(str(a), str(b)) else Severity.CONFLICT
    if kind is Kind.YEAR:
        gap = abs(int(a) - int(b))
        return None if gap == 0 else (Severity.SMALL if gap == 1 else Severity.CONFLICT)
    if kind is Kind.DATE:
        gap = _days(a, b)
        if gap is None:
            return None if str(a) == str(b) else Severity.CONFLICT
        return None if gap <= DATE_TOLERANCE else Severity.CONFLICT
    if kind is Kind.RUNTIME:
        return None if abs(int(a) - int(b)) <= RUNTIME_TOLERANCE else Severity.SMALL
    if kind is Kind.ID:
        return None if str(a).lower() == str(b).lower() else Severity.SERIOUS
    return None if a == b else Severity.CONFLICT  # Kind.EXACT


_REASON = {
    Severity.SMALL: "klein verschil, alleen gesignaleerd",
    Severity.CONFLICT: "providers wijken af",
    Severity.SERIOUS: "providers koppelen een ander ID: mogelijk een verkeerde koppeling",
}


def merge_field(
    name: str, rule: FieldRule, values: Mapping[ProviderName, Any], names: Mapping[ProviderName, set[str]] | None = None
):
    """Kies de waarde voor één veld. Geeft ``(waarde, bron, conflict | None)``.

    ``names``: per provider alle titels (titel én originele titel). Een titel geldt dan als gelijk
    als één van de namen van de ene provider overeenkomt met één van de andere: OMDb geeft soms
    de originele titel waar TMDb de Engelse geeft ('Astérix et Cléopâtre' / 'Asterix and Cleopatra').
    """
    present = {p: v for p, v in ((p, normalize(v)) for p, v in values.items()) if v is not None}
    if not present:
        return None, None, None
    ordered = [p for p in rule.order if p in present] + [p for p in present if p not in rule.order]
    source = ordered[0]
    chosen = present[source]
    compared = [p for p in ordered if rule.compare is None or p in rule.compare]
    worst: Severity | None = None
    for p in compared:
        if p is source:
            continue
        found = difference(rule.kind, chosen, present[p])
        if found is not None and rule.kind is Kind.TITLE and names and _same_work(names.get(source), names.get(p)):
            found = None
        if found is not None and (worst is None or _rank(found) > _rank(worst)):
            worst = found
    if worst is None or (rule.compare is not None and source not in rule.compare):
        return chosen, source, None
    shown = {p: present[p] for p in ordered if p in compared}
    reason = f"{_REASON[worst]}; gekozen {source.value} (prioriteit {' > '.join(p.value for p in rule.order)})"
    return chosen, source, ConflictRecord(name, chosen, source, shown, worst, reason)


def _same_work(a: set[str] | None, b: set[str] | None) -> bool:
    return bool(a and b) and any(titles_match(x, y) for x in a for y in b)


def _rank(s: Severity) -> int:
    return (Severity.SMALL, Severity.CONFLICT, Severity.SERIOUS).index(s)


def merge_values(rules: Mapping[str, FieldRule], per_field: Mapping[str, Mapping[ProviderName, Any]]) -> Merged:
    values: dict[str, Any] = {}
    sources: dict[str, ProviderName] = {}
    conflicts: list[ConflictRecord] = []
    missing: list[str] = []
    names: dict[ProviderName, set[str]] = {}
    for title_field in ("title", "original_title"):
        for p, v in per_field.get(title_field, {}).items():
            if normalize(v) is not None:
                names.setdefault(p, set()).add(normalize(v))
    for name, rule in rules.items():
        value, source, conflict = merge_field(name, rule, per_field.get(name, {}), names)
        values[name] = value
        if source is None:
            if rule.required:
                missing.append(name)
            continue
        sources[name] = source
        if conflict is not None:
            conflicts.append(conflict)
    return Merged(values, sources, tuple(conflicts), tuple(missing))


# --- gestandaardiseerde resultaten (spec §3.9.7) ------------------------------------------


@dataclass(frozen=True)
class MovieMeta:
    title: str | None
    year: int | None
    ids: ProviderIds
    original_title: str | None = None
    overview: str | None = None
    runtime_minutes: int | None = None
    genres: tuple[str, ...] = ()
    rating: float | None = None
    votes: int | None = None
    sources: dict[str, ProviderName] = field(default_factory=dict)
    conflicts: tuple[ConflictRecord, ...] = ()
    missing_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class SeriesMeta:
    title: str | None
    year: int | None
    ids: ProviderIds
    original_title: str | None = None
    overview: str | None = None
    genres: tuple[str, ...] = ()
    rating: float | None = None
    votes: int | None = None
    season_count: int | None = None
    sources: dict[str, ProviderName] = field(default_factory=dict)
    conflicts: tuple[ConflictRecord, ...] = ()
    missing_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class SeasonMeta:
    number: int
    name: str | None
    year: int | None
    episode_count: int | None
    season_ids: dict[ProviderName, int] = field(default_factory=dict)  # exclusief per provider
    sources: dict[str, ProviderName] = field(default_factory=dict)
    conflicts: tuple[ConflictRecord, ...] = ()
    missing_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class EpisodeMeta:
    season: int
    number: int
    title: str | None
    aired: str | None
    overview: str | None = None
    runtime_minutes: int | None = None
    imdb: str | None = None
    episode_ids: dict[ProviderName, int] = field(default_factory=dict)  # exclusief per provider
    sources: dict[str, ProviderName] = field(default_factory=dict)
    conflicts: tuple[ConflictRecord, ...] = ()
    missing_fields: tuple[str, ...] = ()


_ID_FIELDS = ("imdb", "tmdb", "tvdb", "tvmaze")


def _collect(records: Mapping[ProviderName, Any], rules: Mapping[str, FieldRule], attr: Mapping[str, str] | None = None):
    attr = attr or {}
    per: dict[str, dict[ProviderName, Any]] = {}
    for name in rules:
        if name in _ID_FIELDS:
            per[name] = {p: getattr(r.ids, name) for p, r in records.items() if r is not None}
        else:
            per[name] = {p: getattr(r, attr.get(name, name), None) for p, r in records.items() if r is not None}
    return per


def _ids(merged: Merged, known: ProviderIds | None) -> ProviderIds:
    """ID's uit de samenvoeging; een al bekend ID gaat nooit verloren."""
    v = merged.values
    ids = ProviderIds(imdb=v.get("imdb"), tmdb=v.get("tmdb"), tvdb=v.get("tvdb"), tvmaze=v.get("tvmaze"))
    if known is None:
        return ids
    return ProviderIds(
        imdb=ids.imdb or known.imdb,
        tmdb=ids.tmdb if ids.tmdb is not None else known.tmdb,
        tvdb=ids.tvdb if ids.tvdb is not None else known.tvdb,
        tvmaze=ids.tvmaze if ids.tvmaze is not None else known.tvmaze,
    )


def _still_missing(merged: Merged, ids: ProviderIds) -> tuple[str, ...]:
    return tuple(f for f in merged.missing if not (f in _ID_FIELDS and getattr(ids, f) is not None))


def merge_movie(records: Mapping[ProviderName, MovieRecord], known_ids: ProviderIds | None = None) -> MovieMeta:
    m = merge_values(MOVIE_FIELDS, _collect(records, MOVIE_FIELDS))
    v, ids = m.values, _ids(m, known_ids)
    return MovieMeta(
        v["title"], v["year"], ids, v["original_title"], v["overview"], v["runtime_minutes"],
        v["genres"] or (), v["rating"], v["votes"], m.sources, m.conflicts, _still_missing(m, ids),
    )


def merge_series(records: Mapping[ProviderName, SeriesRecord], known_ids: ProviderIds | None = None) -> SeriesMeta:
    m = merge_values(SERIES_FIELDS, _collect(records, SERIES_FIELDS))
    v, ids = m.values, _ids(m, known_ids)
    return SeriesMeta(
        v["title"], v["year"], ids, v["original_title"], v["overview"], v["genres"] or (),
        v["rating"], v["votes"], v["season_count"], m.sources, m.conflicts, _still_missing(m, ids),
    )


def merge_season(
    number: int, records: Mapping[ProviderName, SeasonRecord], episode_counts: Mapping[ProviderName, int] | None = None
) -> SeasonMeta:
    per = _collect(records, SEASON_FIELDS)
    if episode_counts:
        # echte tellingen (bijv. TVDB telt pas bij het opvragen van de afleveringen) gaan voor
        per["episode_count"] = {**per.get("episode_count", {}), **episode_counts}
    m = merge_values(SEASON_FIELDS, per)
    v = m.values
    season_ids = {p: r.provider_season_id for p, r in records.items() if r is not None and r.provider_season_id is not None}
    return SeasonMeta(number, v["name"], v["year"], v["episode_count"], season_ids, m.sources, m.conflicts, m.missing)


def merge_episode(season: int, number: int, records: Mapping[ProviderName, EpisodeRecord | None]) -> EpisodeMeta:
    present = {p: r for p, r in records.items() if r is not None}
    per = {name: {p: getattr(r, name, None) for p, r in present.items()} for name in EPISODE_FIELDS}
    m = merge_values(EPISODE_FIELDS, per)
    v = m.values
    episode_ids = {p: r.provider_episode_id for p, r in present.items() if r.provider_episode_id is not None}
    return EpisodeMeta(
        season, number, v["title"], v["aired"], v["overview"], v["runtime_minutes"], v["imdb"], episode_ids,
        m.sources, m.conflicts, m.missing,
    )
