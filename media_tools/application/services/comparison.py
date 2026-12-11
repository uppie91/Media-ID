"""Vergelijk seizoenen en afleveringen tussen providers, zodat afwijkingen zichtbaar worden.

Dit is alleen-lezen diagnostiek; er wordt niets gekozen of samengevoegd.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from media_tools.domain.models import EpisodeRecord, LookupResult, ProviderName, SeasonRecord
from media_tools.domain.titles import titles_match


@dataclass(frozen=True)
class EpisodeRow:
    number: int
    by_provider: dict[ProviderName, EpisodeRecord | None]
    issues: tuple[str, ...]


def compare_episodes(results: Mapping[ProviderName, LookupResult]) -> list[EpisodeRow]:
    usable = {p: {e.number: e for e in r.value} for p, r in results.items() if r.ok}
    numbers = sorted({n for eps in usable.values() for n in eps})
    rows: list[EpisodeRow] = []
    for number in numbers:
        per = {p: eps.get(number) for p, eps in usable.items()}
        present = {p: e for p, e in per.items() if e is not None}
        issues: list[str] = []
        missing = [p.value for p, e in per.items() if e is None]
        if missing:
            issues.append("ontbreekt bij " + ", ".join(missing))
        dates = {e.aired for e in present.values() if e.aired}
        if len(dates) > 1:
            issues.append("uitzenddatum verschilt")
        titled = [e.title for e in present.values() if e.title]
        if any(not titles_match(titled[0], t) for t in titled[1:]):
            issues.append("titel verschilt")
        rows.append(EpisodeRow(number, per, tuple(issues)))
    return rows


def compare_seasons(results: Mapping[ProviderName, LookupResult]) -> list[str]:
    """Korte meldingen over seizoennummers die niet bij alle providers voorkomen."""
    usable: dict[ProviderName, set[int]] = {}
    for provider, result in results.items():
        if result.ok:
            seasons: tuple[SeasonRecord, ...] = result.value
            usable[provider] = {s.number for s in seasons}
    if len(usable) < 2:
        return []
    everything = set().union(*usable.values())
    notes = []
    for provider, numbers in usable.items():
        missing = sorted(everything - numbers)
        if missing:
            notes.append(f"{provider.value} mist seizoen(en) {missing}")
    return notes
