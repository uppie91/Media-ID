"""``media-id controle series``: identificeer een vaste lijst lastige series tegen de echte providers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, TextIO

from media_tools.application.services.identification_service import Identification, IdentificationService
from media_tools.domain.models import LookupStatus, MediaKind
from media_tools.domain.titles import format_title_year


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    if path is None:
        text = resources.files("media_tools.diagnostics").joinpath("series_cases.json").read_text(encoding="utf-8")
    else:
        text = path.read_text(encoding="utf-8")
    return json.loads(text)["cases"]


@dataclass(frozen=True)
class CaseOutcome:
    verdict: str  # OK, FOUT, LET OP, INFO
    problems: tuple[str, ...]


def evaluate(case: dict[str, Any], result: Identification) -> CaseOutcome:
    expected = case.get("verwacht") or {}
    problems: list[str] = []
    if expected.get("geen_keuze"):
        if result.chosen is not None:
            problems.append(f"koos zelf '{format_title_year(result.chosen.title, result.chosen.year)}', terwijl dat niet eenduidig is")
    else:
        if result.status is not LookupStatus.FOUND:
            problems.append("niet geïdentificeerd")
        for key in ("imdb", "tmdb", "tvdb"):
            want = expected.get(key)
            got = getattr(result.ids, key)
            if want is not None and got != want:
                problems.append(f"{key}: verwacht {want}, kreeg {got}")
    if problems:
        return CaseOutcome("FOUT", tuple(problems))
    if result.warnings:
        return CaseOutcome("LET OP", result.warnings)
    if not expected:
        return CaseOutcome("INFO", ())
    return CaseOutcome("OK", ())


def run_series_check(service, out: TextIO, path: Path | None = None, verbose: bool = False) -> int:
    ident = IdentificationService(service)
    cases = load_cases(path)
    counts: dict[str, int] = {}
    for case in cases:
        result = ident.identify(MediaKind.SERIES, case["titel"], case.get("jaar"))
        outcome = evaluate(case, result)
        counts[outcome.verdict] = counts.get(outcome.verdict, 0) + 1
        label = f"{case['titel']}" + (f" ({case['jaar']})" if case.get("jaar") else "")
        ids = result.ids
        found = format_title_year(result.chosen.title, result.chosen.year) if result.chosen else "-"
        print(f"[{outcome.verdict:6}] {label:45} -> {found}", file=out)
        print(f"          imdb={ids.imdb} tmdb={ids.tmdb} tvdb={ids.tvdb}   reden: {case.get('reden', '')}", file=out)
        statuses = "  ".join(f"{p.value}:{r.status.value}" for p, r in (result.details or result.searches).items())
        print(f"          {statuses}", file=out)
        for problem in outcome.problems:
            print(f"          ! {problem}", file=out)
        if verbose or outcome.verdict != "OK":
            for note in result.notes:
                print(f"          - {note}", file=out)
            for option in result.options[:5]:
                print(f"          ? kandidaat [{option.provider.value}] {format_title_year(option.title, option.year)}", file=out)
    summary = ", ".join(f"{v}: {n}" for v, n in sorted(counts.items()))
    print(f"\n{len(cases)} series gecontroleerd. {summary}", file=out)
    return 1 if counts.get("FOUT") else 0
