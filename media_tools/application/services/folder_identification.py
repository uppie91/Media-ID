"""Per gescande filmmap: titel + jaar uit de mapnaam identificeren, net als ``media-id query film``.

Niet-interactief: bij twijfel wordt niets gekozen maar krijgt de regel status KEUZE. ID's die al
in de mapnaam staan worden niet gebruikt om te zoeken, alleen om het resultaat mee te vergelijken.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from media_tools.application.services.identification_service import Identification, IdentificationService
from media_tools.domain.models import CancelToken, LookupStatus, MediaKind, ProviderIds
from media_tools.domain.folder_names import ScannedFolder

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


def identify_folder(
    ident: IdentificationService, folder: ScannedFolder, cancel: CancelToken | None = None, three_d: bool = False
) -> FolderResult:
    """``three_d``: de map staat in een 3D-verzameling (ook zonder '3D' in de naam)."""
    if folder.error:
        return FolderResult(folder, ScanStatus.ERROR, remark=folder.error)
    parsed = folder.parsed
    if parsed is None or not parsed.title:
        return FolderResult(folder, ScanStatus.NOT_FOUND, remark="geen titel in mapnaam")
    min_year = FIRST_3D_YEAR if (three_d or _is_3d(folder)) else None
    result = ident.identify(MediaKind.MOVIE, parsed.title, parsed.year, cancel, min_year)
    if result.chosen is None and not result.options and any(r.status in SEARCHABLE for r in result.searches.values()):
        result = ident.identify_by_spelling(MediaKind.MOVIE, parsed.title, parsed.year, cancel, min_year) or result
    remarks: list[str] = []
    if parsed.year is None:
        remarks.append("geen jaartal in mapnaam")

    if result.chosen is None:
        if result.options:
            count = len(result.options)
            remarks.insert(0, f"{count} {'kandidaat' if count == 1 else 'kandidaten'}")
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
        remarks = diffs + remarks
    elif any(getattr(parsed.ids, k) for k in ("imdb", "tmdb", "tvdb")):
        remarks.insert(0, "ID's in mapnaam kloppen")
    return FolderResult(folder, status, chosen.title, chosen.year, result.ids, "; ".join(remarks), result)
