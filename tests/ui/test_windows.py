"""Startvenster en bibliotheekvenster met nep-mappen (geen netwerk, geen providers)."""

from __future__ import annotations

from pathlib import Path

import pytest

from media_tools.application.services.library import LibrarySection, library_sections
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from media_tools.ui.library_window import (
    LOADED,
    PATH_ROLE,
    STATE_ROLE,
    LibraryWindow,
    level_name,
)
from media_tools.ui.start_window import StartWindow

pytestmark = pytest.mark.ui


@pytest.fixture
def bibliotheek(tmp_path: Path) -> dict[str, Path]:
    films = tmp_path / "Films"
    (films / "Action (1983 - 2026)" / "Heat (1995)").mkdir(parents=True)
    (films / "Action (1983 - 2026)" / "Heat (1995)" / "Heat (1995).mkv").write_bytes(b"")
    (films / "Drama").mkdir()
    series = tmp_path / "Series"
    (series / "Bones (2005)" / "Bones Season 01").mkdir(parents=True)
    return {"films": films, "series": series, "missing": tmp_path / "3D-weg"}


def _children(window: LibraryWindow, item) -> list[str]:
    return [item.child(r).text() for r in range(item.rowCount())]


def _root(window: LibraryWindow):
    return window.model.item(0)


def test_startvenster_toont_drie_bibliotheken_en_bereikbaarheid(qtbot, bibliotheek) -> None:
    sections = library_sections({"films": (str(bibliotheek["films"]),), "3d": (str(bibliotheek["missing"]),)})
    window = StartWindow(sections, list_entries)
    qtbot.addWidget(window)
    assert [b.text() for b in window.buttons.values()] == ["Films", "3D", "Series"]
    assert not window.buttons["series"].isEnabled()
    assert "Geen pad in config.json" in window.status_labels["series"].text()
    qtbot.waitUntil(lambda: window._pending == 0)
    assert "bereikbaar" in window.status_labels["films"].text()
    assert "niet bereikbaar: map niet gevonden" in window.status_labels["3d"].text()


def test_klik_opent_een_venster_per_bibliotheek(qtbot, bibliotheek) -> None:
    sections = library_sections({"films": (str(bibliotheek["films"]),)})
    window = StartWindow(sections, list_entries)
    qtbot.addWidget(window)
    window.buttons["films"].click()
    first = window.windows["films"]
    qtbot.addWidget(first)
    assert first.isVisible() and first.windowTitle() == "Media-ID – Films"
    window.buttons["films"].click()
    assert window.windows["films"] is first  # geen tweede venster


def test_boom_laadt_eerste_laag_en_dieper_bij_openklappen(qtbot, bibliotheek) -> None:
    section = LibrarySection("films", "Films", (str(bibliotheek["films"]),))
    window = LibraryWindow(section, list_entries)
    qtbot.addWidget(window)
    root = _root(window)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    assert _children(window, root) == ["Action (1983 - 2026)", "Drama"]
    assert window.model.horizontalHeaderItem(0).text() == "Genres"

    genre = root.child(0)
    window.tree.expand(genre.index())
    qtbot.waitUntil(lambda: genre.data(STATE_ROLE) == LOADED)
    assert _children(window, genre) == ["Heat (1995)"]  # alleen mappen, geen bestanden

    drama = root.child(1)
    window.tree.expand(drama.index())
    qtbot.waitUntil(lambda: drama.data(STATE_ROLE) == LOADED)
    assert _children(window, drama) == ["(geen submappen)"]


def test_selectie_vult_detailpaneel(qtbot, bibliotheek) -> None:
    section = LibrarySection("series", "Series", (str(bibliotheek["series"]),))
    window = LibraryWindow(section, list_entries)
    qtbot.addWidget(window)
    root = _root(window)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    window.tree.setCurrentIndex(root.child(0).index())
    assert window.lbl_title.text() == "Bones (2005)"
    assert window.lbl_level.text() == "Serie"
    assert window.lbl_path.text() == str(bibliotheek["series"] / "Bones (2005)")


def test_onbereikbare_hoofdmap_geeft_melding(qtbot, bibliotheek) -> None:
    section = LibrarySection("3d", "3D", (str(bibliotheek["missing"]),))
    window = LibraryWindow(section, list_entries)
    qtbot.addWidget(window)
    root = _root(window)
    qtbot.waitUntil(lambda: root.rowCount() == 1 and root.child(0).text().startswith("Kan map niet lezen"))


def test_verversen_behoudt_opengeklapte_mappen_en_selectie(qtbot, bibliotheek) -> None:
    section = LibrarySection("films", "Films", (str(bibliotheek["films"]),))
    window = LibraryWindow(section, list_entries)
    qtbot.addWidget(window)
    root = _root(window)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    genre = root.child(0)
    window.tree.expand(genre.index())
    qtbot.waitUntil(lambda: genre.data(STATE_ROLE) == LOADED)
    window.tree.setCurrentIndex(genre.child(0).index())
    selected = window.selected_path()

    (bibliotheek["films"] / "Comedy").mkdir()
    window.refresh()
    qtbot.waitUntil(lambda: window.selected_path() == selected)
    root = _root(window)
    assert _children(window, root) == ["Action (1983 - 2026)", "Comedy", "Drama"]
    assert root.child(0).data(PATH_ROLE) == str(bibliotheek["films"] / "Action (1983 - 2026)")


def test_niveaunamen() -> None:
    assert level_name("films", 1) == "Genre"
    assert level_name("3d", 1) == "Film"
    assert level_name("series", 2) == "Seizoen"
    assert level_name("films", 5) == "Map"
