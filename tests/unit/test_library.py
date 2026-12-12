"""Bibliotheken en mappen voor de GUI (alleen-lezen, nep-mappen)."""

from __future__ import annotations

from pathlib import Path

from media_tools.application.services.library import (
    check_root,
    child_folders,
    library_sections,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries


def test_altijd_drie_bibliotheken_in_vaste_volgorde() -> None:
    sections = library_sections({"series": ("S",), "films": ("F1", "F2")})
    assert [(s.kind, s.label, s.paths) for s in sections] == [
        ("films", "Films", ("F1", "F2")),
        ("3d", "3D", ()),
        ("series", "Series", ("S",)),
    ]
    assert not sections[1].configured


def test_check_root(tmp_path: Path) -> None:
    assert check_root(str(tmp_path), list_entries).available
    missing = check_root(str(tmp_path / "bestaat-niet"), list_entries)
    assert not missing.available and missing.reason == "map niet gevonden"


def test_check_root_netwerkfout() -> None:
    def kapot(path: str):
        raise OSError(64, "De netwerknaam is niet meer beschikbaar")

    state = check_root(r"\\RASNAS\Films", kapot)
    assert not state.available and "netwerknaam" in state.reason


def test_child_folders_alleen_mappen_gesorteerd(tmp_path: Path) -> None:
    for name in ("Thriller", "action", "Drama", ".verborgen", "@eaDir"):
        (tmp_path / name).mkdir()
    (tmp_path / "los.mkv").write_bytes(b"")
    names = [f.name for f in child_folders(str(tmp_path), list_entries)]
    assert names == ["action", "Drama", "Thriller"]
