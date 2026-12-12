"""Bibliotheken (Films, 3D, Series) en hun mappen, voor de GUI. Alleen-lezen.

Er wordt alleen naar mapnamen gekeken; het lezen zelf gebeurt via een meegegeven
``listdir``-functie (in de app ``folder_scanner.list_entries``, in tests een nep-functie).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

LIBRARY_KINDS = ("films", "3d", "series")
LIBRARY_LABELS = {"films": "Films", "3d": "3D", "series": "Series"}
# Wat de eerste laag onder de hoofdmap bevat (kolomkop in de boom).
FIRST_LEVEL_LABELS = {"films": "Genres", "3d": "Films", "series": "Series"}


class DirEntry(Protocol):
    name: str
    path: str
    is_dir: bool


ListDir = Callable[[str], Iterable[DirEntry]]


@dataclass(frozen=True)
class LibrarySection:
    """Eén soort bibliotheek met de paden uit config.json (kan leeg zijn)."""

    kind: str
    label: str
    paths: tuple[str, ...]

    @property
    def configured(self) -> bool:
        return bool(self.paths)


@dataclass(frozen=True)
class RootState:
    path: str
    available: bool
    reason: str = ""  # waarom niet bereikbaar


@dataclass(frozen=True)
class FolderNode:
    name: str
    path: str


def library_sections(media: Mapping[str, Iterable[str]]) -> list[LibrarySection]:
    """Altijd Films, 3D en Series, in die volgorde; paden uit ``media`` (config.json)."""
    return [LibrarySection(kind, LIBRARY_LABELS[kind], tuple(media.get(kind, ()))) for kind in LIBRARY_KINDS]


def check_root(path: str, listdir: ListDir) -> RootState:
    """Is de hoofdmap leesbaar? Kan op een onbereikbare netwerkschijf even duren (dus niet op de UI-thread)."""
    try:
        listdir(path)
    except FileNotFoundError:
        return RootState(path, False, "map niet gevonden")
    except NotADirectoryError:
        return RootState(path, False, "geen map")
    except PermissionError:
        return RootState(path, False, "geen toegang")
    except OSError as exc:
        return RootState(path, False, exc.strerror or "niet leesbaar")
    return RootState(path, True)


def child_folders(path: str, listdir: ListDir) -> list[FolderNode]:
    """De submappen direct onder ``path`` (geen bestanden), op naam gesorteerd. Kan OSError geven."""
    folders = [FolderNode(e.name, e.path) for e in listdir(path) if e.is_dir]
    return sorted(folders, key=lambda f: f.name.casefold())
