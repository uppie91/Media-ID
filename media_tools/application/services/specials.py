"""Echte specials (seizoen 0) scheiden van extra's.

TVDB-seizoen 0 bevat naast de echte specials ook making-ofs, minisodes, prequels en
documentaires. Uit de live controle op Doctor Who (22 bekende specials tussen 169
afleveringen) bleek deze regel precies te werken, op één geval na:

    echte special = TVDB-lengte >= 40 minuten  én  TVMaze noemt hem 'significant_special'

TVMaze heeft geen seizoen 0: specials staan daar los, met het type ``significant_special``
(hoort bij het verhaal) of ``insignificant_special`` (extra). De koppeling TVDB <-> TVMaze
gaat op datum (±1 dag) en titel, met de lengte als beslisser bij meerdere kandidaten.

Uitzonderingen die de regel niet goed doet, staan per serie in ``data/special_overrides.json``
en worden altijd zichtbaar gemeld ('handmatig uitgesloten'/'handmatig toegevoegd').
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from importlib import resources
from typing import Any

from media_tools.domain.models import EpisodeRecord
from media_tools.domain.titles import titles_match

MIN_RUNTIME = 40  # minuten; minisodes en prequels zijn veel korter
RUNTIME_TOLERANCE = 15  # minuten, bij koppelen op lengte
SIGNIFICANT = "significant_special"


def _days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return None


def assign(tvdb: tuple[EpisodeRecord, ...], others: tuple[EpisodeRecord, ...]) -> dict[int, EpisodeRecord]:
    """Koppel afleveringen van een andere bron aan TVDB-afleveringen (sleutel: TVDB-nummer).

    Eerst op datum (±1 dag) én titel. Zonder titelmatch: als er binnen ±1 dag maar één
    TVDB-aflevering is, die; anders die met de dichtstbijzijnde lengte (max. 15 min verschil;
    een lengte van 0 of leeg betekent 'onbekend' en telt niet mee), zodat bijv.
    'The End of Time, Part One' (60 min) niet aan een minisode van 3 min hangt.
    """
    result: dict[int, tuple[EpisodeRecord, bool]] = {}
    for o in others:
        near = [e for e in tvdb if (d := _days(e.aired, o.aired)) is not None and d <= 1]
        if not near:
            continue
        titled = [e for e in near if e.title and o.title and titles_match(e.title, o.title)]
        if titled:
            best, by_title = titled[0], True
        elif len(near) == 1:
            best, by_title = near[0], False
        else:
            # bewust truthy: lengte 0 is bij deze bronnen "onbekend", geen echte lengte
            timed = [e for e in near if e.runtime_minutes and o.runtime_minutes]
            if not timed:
                continue
            best = min(timed, key=lambda e: abs(e.runtime_minutes - o.runtime_minutes))
            if abs(best.runtime_minutes - o.runtime_minutes) > RUNTIME_TOLERANCE:
                continue
            by_title = False
        current = result.get(best.number)
        if current is None or (by_title and not current[1]):
            result[best.number] = (o, by_title)
    return {n: o for n, (o, _) in result.items()}


def load_overrides() -> dict[str, Any]:
    text = resources.files("media_tools.data").joinpath("special_overrides.json").read_text(encoding="utf-8")
    return json.loads(text).get("series", {})


@dataclass(frozen=True)
class SpecialVerdict:
    episode: EpisodeRecord  # TVDB S00Exx
    is_special: bool
    reason: str
    tvmaze: EpisodeRecord | None = None
    tmdb: EpisodeRecord | None = None


def _override(entries: list[dict[str, Any]], e: EpisodeRecord) -> dict[str, Any] | None:
    for entry in entries:
        year = entry.get("jaar")
        if e.title and titles_match(entry.get("titel", ""), e.title) and (year is None or (e.aired or "")[:4] == str(year)):
            return entry
    return None


def classify(
    tvdb: tuple[EpisodeRecord, ...],
    tvmaze: tuple[EpisodeRecord, ...],
    tmdb: tuple[EpisodeRecord, ...] = (),
    overrides: dict[str, Any] | None = None,
) -> list[SpecialVerdict]:
    """Beoordeel elke TVDB-aflevering uit seizoen 0: echte special of extra, met reden."""
    overrides = overrides or {}
    maze = assign(tvdb, tvmaze)
    tm = assign(tvdb, tmdb)
    verdicts = []
    for e in sorted(tvdb, key=lambda e: e.number):
        m = maze.get(e.number)
        if (entry := _override(overrides.get("uitsluiten", []), e)) is not None:
            verdict = (False, f"handmatig uitgesloten: {entry.get('reden', '')}".rstrip(": "))
        elif (entry := _override(overrides.get("toevoegen", []), e)) is not None:
            verdict = (True, f"handmatig toegevoegd: {entry.get('reden', '')}".rstrip(": "))
        elif (e.runtime_minutes or 0) < MIN_RUNTIME:
            verdict = (False, f"korter dan {MIN_RUNTIME} min" if e.runtime_minutes else "lengte onbekend")
        elif m is None:
            verdict = (False, "niet als special bij TVMaze")
        elif m.special_type != SIGNIFICANT:
            verdict = (False, "TVMaze: extra (insignificant)")
        else:
            verdict = (True, f"{e.runtime_minutes} min en TVMaze: hoort bij het verhaal")
        verdicts.append(SpecialVerdict(e, verdict[0], verdict[1], m, tm.get(e.number)))
    return verdicts
