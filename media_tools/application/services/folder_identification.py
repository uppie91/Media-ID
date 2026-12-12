"""Per gescande map: titel + jaar uit de naam identificeren, net als ``media-id query film|serie``.

Ook: welke gescande mappen een eenheid vormen (film, los bestand, serie) en de controle van het
jaarbereik van genre-/collectiemappen ('Action (1983 - 2026)' = oudste en nieuwste film eronder).

Niet-interactief: bij twijfel wordt niets gekozen maar krijgt de regel status KEUZE. ID's die al
in de mapnaam staan worden niet gebruikt om te zoeken, alleen om het resultaat mee te vergelijken.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from enum import Enum

from media_tools.application.services.identification_service import PRIMARY_ORDER, Identification, IdentificationService
from media_tools.domain.folder_names import FolderRole, ScannedFolder, is_extras_folder, parse_folder_name, season_number_from_folder
from media_tools.domain.models import CancelToken, LookupStatus, MediaKind, ProviderIds, ProviderName

SEARCHABLE = (LookupStatus.FOUND, LookupStatus.NOT_FOUND)
# Moderne 3D-films (digitale 3D) bestaan vanaf ongeveer 2003. Zonder jaartal in de mapnaam kijken we
# bij 3D-films eerst naar kandidaten vanaf dit jaar ('The Hobbit 3D' is niet de tekenfilm uit 1977).
FIRST_3D_YEAR = 2003


class ScanStatus(str, Enum):
    OK = "OK"
    CHECK = "LET OP"        # gevonden, maar met waarschuwing of afwijkend jaar
    CHOICE = "KEUZE"        # meerdere kandidaten, geen automatische keuze
    NOT_FOUND = "NIET GEVONDEN"
    MISMATCH = "WIJKT AF"   # ID in de mapnaam verschilt van het gevonden ID
    ERROR = "FOUT"          # map onleesbaar of providers onbereikbaar
    EMPTY = "LEEG"          # map zonder videobestanden
    SKIPPED = "OVERGESLAGEN"  # niet opgezocht (bijv. los afleveringsbestand)
    MISSING = "ONTBREEKT"   # seizoen bestaat bij de provider, maar er is geen map voor
    NOT_AIRED = "NOG NIET UITGEZONDEN"  # seizoen bekend bij de provider, nog geen aflevering uitgezonden


@dataclass(frozen=True)
class FolderResult:
    folder: ScannedFolder
    status: ScanStatus
    title: str | None = None
    year: int | None = None
    ids: ProviderIds = ProviderIds()
    remark: str = ""
    identification: Identification | None = None


def _id_differences(expected: ProviderIds, found: ProviderIds) -> list[str]:
    diffs = []
    for key in ("imdb", "tmdb", "tvdb"):
        ours, theirs = getattr(expected, key), getattr(found, key)
        if ours is not None and theirs is not None and ours != theirs:
            diffs.append(f"{key} in mapnaam {ours}, gevonden {theirs}")
    return diffs


def _is_3d(folder: ScannedFolder) -> bool:
    return folder.parsed is not None and any("3d" in t.casefold() or "sbs" in t.casefold() for t in folder.parsed.tags)


# --- eenheden ------------------------------------------------------------------------

@dataclass(frozen=True)
class ScanUnit:
    folder: ScannedFolder
    note: str = ""      # bijv. 'los bestand', '5 seizoenen'
    identify: bool = True
    seasons: tuple[ScannedFolder, ...] = ()  # series: de seizoens- en extra'smappen eronder


def empty_remark(folder: ScannedFolder) -> str:
    if folder.other_exts:
        return "geen videobestanden; wel: " + ", ".join(folder.other_exts)
    return "geen videobestanden (ook niet in submappen)"


def _season_like(name: str) -> bool:
    return season_number_from_folder(name) is not None or is_extras_folder(name)


def scan_units(entries: list[ScannedFolder], kind: MediaKind) -> list[ScanUnit]:
    """Welke gescande items een regel in het overzicht worden.

    Films: elke mediamap en elk los videobestand. Series: een seizoensmap ('Season 1', 'Seizoen 01',
    'Specials', ...) hoort bij de map erboven; die serie-map wordt één regel met het aantal seizoenen.
    Lege mappen en fouten worden ook een regel (niet opgezocht); groeperingsmappen niet.
    """
    units: list[ScanUnit] = []
    series: dict[str, list[ScannedFolder]] = {}
    # mappen met seizoensmappen eronder: een andere submap met video's daarin ('The Pretender Movies')
    # hoort ook bij die serie en is geen eigen serie
    series_dirs = {
        os.path.dirname(e.path) for e in entries
        if kind is MediaKind.SERIES and _season_like(e.name) and os.path.dirname(e.relative)
    }
    for e in entries:
        if e.role is FolderRole.GROUP:
            continue
        season_of_series = kind is MediaKind.SERIES and os.path.dirname(e.relative) and (
            _season_like(e.name) or (e.role is FolderRole.MEDIA and os.path.dirname(e.path) in series_dirs)
        )
        if e.role in (FolderRole.EMPTY, FolderRole.ERROR) and not (season_of_series and e.role is FolderRole.EMPTY):
            units.append(ScanUnit(e, identify=False))
        elif e.role is FolderRole.FILE:
            if kind is MediaKind.SERIES:
                units.append(ScanUnit(e, "los bestand", identify=False))
            else:
                units.append(ScanUnit(e, "los bestand"))
        elif season_of_series:  # ook een lege seizoensmap hoort bij de serie
            key = os.path.dirname(e.path)
            if key not in series:
                parent = os.path.dirname(e.relative)
                name = os.path.basename(parent)
                series[key] = []
                units.append(ScanUnit(ScannedFolder(key, name, parent, parse_folder_name(name), role=FolderRole.MEDIA), "__serie__"))
            series[key].append(e)
        else:
            units.append(ScanUnit(e))
    out = []
    for u in units:
        if u.note == "__serie__":
            seasons = tuple(series[u.folder.path])
            n = sum(1 for s in seasons if season_number_from_folder(s.name) is not None)
            u = replace(u, folder=replace(u.folder, videos=sum(s.videos for s in seasons)),
                        note=f"{n} {'seizoen' if n == 1 else 'seizoenen'}", seasons=seasons)
        out.append(u)
    return sorted(out, key=lambda u: u.folder.relative.casefold())


# --- jaarbereik van genre-/collectiemappen ------------------------------------------------

@dataclass(frozen=True)
class RangeCheck:
    folder: ScannedFolder
    expected: tuple[int, int]
    actual: tuple[int, int] | None
    count: int           # eenheden eronder
    without_year: int    # waarvan zonder jaartal in de naam

    @property
    def ok(self) -> bool:
        return self.actual == self.expected


def check_ranges(entries: list[ScannedFolder], units: list[ScanUnit]) -> list[RangeCheck]:
    """Vergelijk het jaarbereik in de naam van een groeperingsmap met de jaartallen (uit de namen)
    van alles wat eronder staat."""
    checks = []
    for g in entries:
        if g.role is not FolderRole.GROUP or g.parsed is None or g.parsed.year_range is None:
            continue
        prefix = g.relative + os.sep
        below = [u for u in units if u.identify and u.folder.relative.startswith(prefix)]
        years = [u.folder.parsed.year for u in below if u.folder.parsed and u.folder.parsed.year]
        actual = (min(years), max(years)) if years else None
        checks.append(RangeCheck(g, g.parsed.year_range, actual, len(below), len(below) - len(years)))
    return sorted(checks, key=lambda c: c.folder.relative.casefold())


# --- identificatie ------------------------------------------------------------------------

def identify_folder(
    ident: IdentificationService, folder: ScannedFolder, cancel: CancelToken | None = None, three_d: bool = False,
    kind: MediaKind = MediaKind.MOVIE, note: str = "", use_ids: bool = False,
) -> FolderResult:
    """``three_d``: de map staat in een 3D-verzameling (ook zonder '3D' in de naam).
    ``use_ids``: staan er ID's in de naam ({imdb-tt...}, [tvdbid-...]), dan wordt daarmee opgezocht
    in plaats van op titel (betrouwbaarder); anders dienen ze alleen ter vergelijking."""
    if folder.error:
        return FolderResult(folder, ScanStatus.ERROR, remark=folder.error)
    if folder.role is FolderRole.EMPTY:
        return FolderResult(folder, ScanStatus.EMPTY, remark=empty_remark(folder))
    parsed = folder.parsed
    if parsed is None or not parsed.title:
        return FolderResult(folder, ScanStatus.NOT_FOUND, remark="geen titel in mapnaam")
    if use_ids and any(getattr(parsed.ids, k) for k in ("imdb", "tmdb", "tvdb")):
        by_ids = _identify_by_ids(ident, folder, kind, note, cancel)
        if by_ids is not None:
            return by_ids
    min_year = FIRST_3D_YEAR if kind is MediaKind.MOVIE and (three_d or _is_3d(folder)) else None
    result = ident.identify(kind, parsed.title, parsed.year, cancel, min_year)
    if result.chosen is None and not result.options and any(r.status in SEARCHABLE for r in result.searches.values()):
        result = ident.identify_by_spelling(kind, parsed.title, parsed.year, cancel, min_year) or result
    remarks: list[str] = [note] if note else []
    if parsed.year is None:
        remarks.append("geen jaartal in mapnaam")

    if result.chosen is None:
        if result.options:
            count = len(result.options)
            remarks.insert(1 if note else 0, f"{count} {'kandidaat' if count == 1 else 'kandidaten'}")
            return FolderResult(folder, ScanStatus.CHOICE, remark="; ".join(remarks), identification=result)
        if not any(r.status in SEARCHABLE for r in result.searches.values()):
            failed = sorted({r.status.value for r in result.searches.values()})
            return FolderResult(folder, ScanStatus.ERROR, remark="providers: " + ", ".join(failed), identification=result)
        return FolderResult(folder, ScanStatus.NOT_FOUND, remark="; ".join(remarks), identification=result)

    chosen = result.chosen
    status = ScanStatus.OK
    if parsed.year is not None and chosen.year is not None and chosen.year != parsed.year:
        status = ScanStatus.CHECK
        remarks.append(f"jaar gevonden {chosen.year}")
    if result.warnings:
        status = ScanStatus.CHECK
        remarks.extend(result.warnings)
    if parsed.year is None:
        status = ScanStatus.CHECK
    diffs = _id_differences(parsed.ids, result.ids)
    if diffs:
        status = ScanStatus.MISMATCH
        remarks = remarks[:1] + diffs + remarks[1:] if note else diffs + remarks
    elif any(getattr(parsed.ids, k) for k in ("imdb", "tmdb", "tvdb")):
        remarks.insert(1 if note else 0, "ID's in mapnaam kloppen")
    return FolderResult(folder, status, chosen.title, chosen.year, result.ids, "; ".join(remarks), result)


def _identify_by_ids(ident: IdentificationService, folder: ScannedFolder, kind: MediaKind, note: str, cancel) -> FolderResult | None:
    parsed = folder.parsed
    ids, details = ident.resolve(kind, parsed.ids, cancel)
    record = next((r.value for p in PRIMARY_ORDER[kind] + (ProviderName.TVMAZE,) if (r := details.get(p)) is not None and r.ok), None)
    if record is None:
        return None  # ID onbekend bij alle providers: dan toch op titel zoeken
    remarks = [note] if note else []
    remarks.append("opgezocht met ID uit mapnaam")
    status = ScanStatus.OK
    diffs = _id_differences(parsed.ids, ids)
    if diffs:
        status = ScanStatus.MISMATCH
        remarks.extend(diffs)
    if parsed.year is not None and record.year is not None and record.year != parsed.year:
        status = ScanStatus.CHECK if status is ScanStatus.OK else status
        remarks.append(f"jaar gevonden {record.year}")
    return FolderResult(folder, status, record.title, record.year, ids, "; ".join(remarks))
