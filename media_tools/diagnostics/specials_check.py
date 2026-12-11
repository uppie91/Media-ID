"""``media-id controle specials``: welke signalen scheiden echte specials van extra's?

Seizoen 0 bevat bij TVDB (en TMDb) naast de echte specials ook allerlei extra's: making-ofs,
minisodes, prequels, documentaires. Dit commando haalt per special alle beschikbare signalen
op en zet ze naast een lijst met de echte specials (``specials_cases.json``). Per kandidaatregel
staat erbij hoeveel echte specials behouden blijven en hoeveel extra's ten onrechte meekomen.
Zo kiezen we de filterregel op basis van echte gegevens in plaats van een gok.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any, TextIO

from media_tools.application.services.identification_service import IdentificationService
from media_tools.domain.models import EpisodeRecord, MediaKind, ProviderIds, ProviderName, SeasonOrder
from media_tools.domain.titles import titles_match

MIN_RUNTIME = 40  # minuten; minisodes en prequels zijn veel korter


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    if path is None:
        text = resources.files("media_tools.diagnostics").joinpath("specials_cases.json").read_text(encoding="utf-8")
    else:
        text = path.read_text(encoding="utf-8")
    return json.loads(text)["cases"]


@dataclass(frozen=True)
class SpecialSignals:
    episode: EpisodeRecord  # TVDB S00Exx
    expected: bool
    tvmaze: EpisodeRecord | None  # zelfde special bij TVMaze (op datum, dan titel)
    in_tmdb: bool  # TMDb seizoen 0 heeft een aflevering op (bijna) dezelfde datum

    @property
    def has_position(self) -> bool:
        e = self.episode
        return e.airs_before_season is not None or e.airs_after_season is not None

    @property
    def long_enough(self) -> bool:
        return (self.episode.runtime_minutes or 0) >= MIN_RUNTIME

    @property
    def tvmaze_significant(self) -> bool:
        return self.tvmaze is not None and self.tvmaze.special_type == "significant_special"


RULES: dict[str, Callable[[SpecialSignals], bool]] = {
    "A  TVDB: plek in de serie (airsBefore/airsAfter)": lambda s: s.has_position,
    f"B  TVDB: lengte >= {MIN_RUNTIME} min": lambda s: s.long_enough,
    "C  TVMaze: significant_special": lambda s: s.tvmaze_significant,
    "D  A en B": lambda s: s.has_position and s.long_enough,
    "E  A en C": lambda s: s.has_position and s.tvmaze_significant,
    "F  B en C": lambda s: s.long_enough and s.tvmaze_significant,
    "G  A en B en C": lambda s: s.has_position and s.long_enough and s.tvmaze_significant,
    "H  TMDb heeft hem ook (zelfde datum)": lambda s: s.in_tmdb,
}


def _days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    try:
        return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return None


RUNTIME_TOLERANCE = 15  # minuten


def _assign(tvdb: tuple[EpisodeRecord, ...], others: tuple[EpisodeRecord, ...]) -> dict[int, EpisodeRecord]:
    """Koppel specials van een andere bron aan TVDB-afleveringen (sleutel: TVDB-nummer).

    Eerst op datum (±1 dag) én titel. Zonder titelmatch: als er binnen ±1 dag maar één
    TVDB-special is, die; anders de TVDB-special met de dichtstbijzijnde lengte (max. 15 min
    verschil; een lengte van 0 of leeg betekent 'onbekend' en telt niet mee),
    zodat bijv. 'The End of Time, Part One' (60 min) niet aan een minisode van 3 min hangt.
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


def collect(tvdb: tuple[EpisodeRecord, ...], tvmaze: tuple[EpisodeRecord, ...], tmdb: tuple[EpisodeRecord, ...],
            expected_ids: set[int]) -> list[SpecialSignals]:
    maze = _assign(tvdb, tvmaze)
    in_tmdb = _assign(tvdb, tmdb)
    return [
        SpecialSignals(e, e.provider_episode_id in expected_ids, maze.get(e.number), e.number in in_tmdb)
        for e in sorted(tvdb, key=lambda e: e.number)
    ]


def verify_reference(specials: list[dict[str, Any]], tvdb: tuple[EpisodeRecord, ...]) -> list[str]:
    """Controleer de referentielijst zelf: bestaat elk ID, hoort de titel erbij, klopt het nummer?

    Bij een onbekend of verkeerd ID wordt de TVDB-aflevering met dezelfde titel voorgesteld.
    """
    by_id = {e.provider_episode_id: e for e in tvdb}
    problems = []
    for s in specials:
        e = by_id.get(s.get("tvdb"))
        want = s.get("titel")
        if e is None:
            alt = next((x for x in tvdb if want and x.title and titles_match(want, x.title)), None)
            hint = f"; TVDB heeft '{want}' als S00E{alt.number:02d} met ID {alt.provider_episode_id}" if alt else ""
            problems.append(f"ID {s.get('tvdb')} ({want}) bestaat niet in TVDB seizoen 0{hint}")
            continue
        if want and e.title and not titles_match(want, e.title):
            alt = next((x for x in tvdb if x.title and titles_match(want, x.title)), None)
            hint = f"; '{want}' is S00E{alt.number:02d} met ID {alt.provider_episode_id}" if alt else ""
            problems.append(f"titel: ID {e.provider_episode_id} is bij TVDB '{e.title}', niet '{want}'{hint}")
        if s.get("nr") is not None and s["nr"] != e.number:
            problems.append(f"nummer: '{e.title}' (ID {e.provider_episode_id}) is bij TVDB S00E{e.number:02d}, lijst zegt E{s['nr']:02d}")
    return problems


@dataclass(frozen=True)
class RuleScore:
    name: str
    kept: int  # echte specials die de regel behoudt
    expected: int
    false_extra: int  # extra's die de regel ten onrechte behoudt
    missed: tuple[SpecialSignals, ...]
    wrong: tuple[SpecialSignals, ...]

    @property
    def perfect(self) -> bool:
        return self.kept == self.expected and self.false_extra == 0


def score(rows: list[SpecialSignals]) -> list[RuleScore]:
    expected = sum(1 for r in rows if r.expected)
    scores = []
    for name, rule in RULES.items():
        missed = tuple(r for r in rows if r.expected and not rule(r))
        wrong = tuple(r for r in rows if not r.expected and rule(r))
        scores.append(RuleScore(name, expected - len(missed), expected, len(wrong), missed, wrong))
    return scores


def _flag(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "ja" if value else "nee"
    return str(value)


def run_specials_check(service, out: TextIO, path: Path | None = None, verbose: bool = False) -> int:
    ident = IdentificationService(service)
    status = 0
    for case in load_cases(path):
        ids, _ = ident.resolve(MediaKind.SERIES, ProviderIds(imdb=case.get("imdb"), tvdb=case.get("tvdb")))
        label = f"{case['titel']}" + (f" ({case['jaar']})" if case.get("jaar") else "")
        print(f"{label}  imdb={ids.imdb} tmdb={ids.tmdb} tvdb={ids.tvdb} tvmaze={ids.tvmaze}", file=out)
        tvdb = service.episodes(ids, 0, SeasonOrder.OFFICIAL, [ProviderName.TVDB])[ProviderName.TVDB]
        if not tvdb.ok:
            print(f"  TVDB seizoen 0 niet op te halen: {tvdb.status.value} {tvdb.message}\n", file=out)
            status = 1
            continue
        tmdb = service.episodes(ids, 0, SeasonOrder.OFFICIAL, [ProviderName.TMDB]).get(ProviderName.TMDB)
        maze_provider = service.provider(ProviderName.TVMAZE)
        maze = maze_provider.get_specials(ids) if maze_provider is not None and hasattr(maze_provider, "get_specials") else None
        for name, result in (("TMDb", tmdb), ("TVMaze", maze)):
            if result is None or not result.ok:
                print(f"  ! {name}: geen specials ({result.status.value if result else 'niet beschikbaar'}); dat signaal telt als 'nee'", file=out)
        expected_ids = {s["tvdb"] for s in case["specials"]}
        rows = collect(tvdb.value, maze.value if maze is not None and maze.ok else (), tmdb.value if tmdb is not None and tmdb.ok else (), expected_ids)
        print(f"  TVDB seizoen 0: {len(rows)} afleveringen, waarvan {sum(r.expected for r in rows)} echte specials volgens de lijst"
              f" ({len(expected_ids)} verwacht)\n", file=out)
        problems = verify_reference(case["specials"], tvdb.value)
        if problems:
            print("  Controle van de referentielijst (ID, titel en nummer tegen TVDB):", file=out)
            for p in problems:
                print(f"    ! {p}", file=out)
            if any(p.startswith(("ID ", "titel")) for p in problems):
                status = 1
        else:
            print("  Referentielijst klopt: alle ID's bestaan in TVDB seizoen 0 met dezelfde titel en hetzelfde nummer.", file=out)
        print(file=out)

        print(f"  {'echt':4} {'nr':>4}  {'titel':38} {'datum':10} {'min':>4} {'vóór':>6} {'na':>3} {'film':4}  {'tvmaze':22} tmdb", file=out)
        for r in rows:
            e = r.episode
            title = (e.title or "-")[:38]
            before = f"{e.airs_before_season}/{e.airs_before_episode}" if e.airs_before_season is not None else "-"
            maze_type = (r.tvmaze.special_type or "?").replace("_special", "") if r.tvmaze else "-"
            print(f"  {'JA' if r.expected else '':4} {e.number:>4}  {title:38} {e.aired or '-':10} {_flag(e.runtime_minutes):>4} {before:>6} "
                  f"{_flag(e.airs_after_season):>3} {_flag(e.is_movie):4}  {maze_type:22} {_flag(r.in_tmdb)}", file=out)

        print(f"\n  {'regel':48} {'echte specials behouden':>24} {'extra ten onrechte erbij':>25}", file=out)
        scores = score(rows)
        for s in scores:
            mark = "  <== klopt precies" if s.perfect else ""
            print(f"  {s.name:48} {f'{s.kept}/{s.expected}':>24} {s.false_extra:>25}{mark}", file=out)
        best = min(scores, key=lambda s: (len(s.missed) + s.false_extra, len(s.missed)))
        print(f"\n  Beste regel: {best.name}", file=out)
        for r in best.missed:
            print(f"    mist:  S00E{r.episode.number:02d} {r.episode.title}", file=out)
        for r in best.wrong[: (None if verbose else 15)]:
            print(f"    extra: S00E{r.episode.number:02d} {r.episode.title}", file=out)
        if not verbose and len(best.wrong) > 15:
            print(f"    ... en nog {len(best.wrong) - 15} (alles met --uitgebreid)", file=out)
        print(file=out)
    return status
