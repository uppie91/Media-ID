"""Hoofdvenster met bibliotheken, mappenboom en details, op nep-mappen (geen netwerk, geen providers)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from media_tools.application.services.library import LibrarySection, library_sections
from media_tools.infrastructure.config.app_config import write_config_template
from media_tools.infrastructure.config.credentials import write_template
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from media_tools.ui.gui import load_sections
from media_tools.ui.library_tree import (
    LOADED,
    PATH_ROLE,
    STATE_ROLE,
    LibraryTree,
    level_name,
)
from media_tools.ui.main_window import EditableFile, MainWindow

pytestmark = pytest.mark.ui


@pytest.fixture
def bibliotheek(tmp_path: Path) -> dict[str, Path]:
    films = tmp_path / "Films"
    (films / "Action (1983 - 2026)" / "Heat (1995)").mkdir(parents=True)
    (films / "Action (1983 - 2026)" / "Heat (1995)" / "Heat (1995).mkv").write_bytes(b"")
    (films / "Drama").mkdir()
    series = tmp_path / "Series"
    (series / "Bones (2005)" / "Bones Season 01").mkdir(parents=True)
    return {"films": films, "series": series, "missing": tmp_path / "3D-weg", "tmp": tmp_path}


def _children(item) -> list[str]:
    return [item.child(r).text() for r in range(item.rowCount())]


def _window(qtbot, media: dict, tmp: Path, opened: list | None = None) -> MainWindow:
    files = [
        EditableFile("config.json", tmp / "config.json", write_config_template),
        EditableFile("secrets.json", tmp / "secrets.json", write_template),
    ]
    holder = {"media": media}
    window = MainWindow(
        lambda: (library_sections(holder["media"]), ""),
        list_entries,
        files,
        (opened.append if opened is not None else lambda p: None),
    )
    window._holder = holder  # voor tests die de configuratie wijzigen
    qtbot.addWidget(window)
    return window


def test_een_venster_met_drie_bibliotheken_en_bereikbaarheid(qtbot, bibliotheek) -> None:
    window = _window(qtbot, {"films": (str(bibliotheek["films"]),), "3d": (str(bibliotheek["missing"]),)}, bibliotheek["tmp"])
    assert [b.text() for b in window.buttons.values()] == ["Films", "3D", "Series"]
    assert not window.buttons["series"].isEnabled()
    assert window.status_labels["series"].text() == "geen pad in config.json"
    qtbot.waitUntil(lambda: window.pending_checks == 0)
    assert window.status_labels["films"].text() == "bereikbaar"
    assert window.status_labels["3d"].text() == "niet bereikbaar: map niet gevonden"
    assert str(bibliotheek["missing"]) in window.buttons["3d"].toolTip()
    # De eerste ingestelde bibliotheek staat meteen open, in hetzelfde venster.
    assert window.active_kind == "films" and window.buttons["films"].isChecked()
    assert window.stack.currentWidget() is window.trees["films"]


def test_wisselen_houdt_boom_per_bibliotheek_en_detailpaneel_volgt(qtbot, bibliotheek) -> None:
    window = _window(qtbot, {"films": (str(bibliotheek["films"]),), "series": (str(bibliotheek["series"]),)}, bibliotheek["tmp"])
    films = window.trees["films"]
    root = films.model.item(0)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    films.tree.setCurrentIndex(root.child(0).index())
    assert window.detail.lbl_title.text() == "Action (1983 - 2026)"
    assert window.detail.lbl_level.text() == "Genre"

    window.buttons["series"].click()
    series = window.trees["series"]
    assert window.stack.currentWidget() is series
    assert window.detail.lbl_title.text() == "Selecteer een map"
    sroot = series.model.item(0)
    qtbot.waitUntil(lambda: sroot.data(STATE_ROLE) == LOADED)
    series.tree.setCurrentIndex(sroot.child(0).index())
    assert window.detail.lbl_level.text() == "Serie"

    window.buttons["films"].click()
    assert window.trees["films"] is films  # zelfde boom, niet opnieuw opgebouwd
    assert window.detail.lbl_title.text() == "Action (1983 - 2026)"


def test_instellingen_bewerken_maakt_sjabloon_en_opent_editor(qtbot, bibliotheek) -> None:
    opened: list[Path] = []
    window = _window(qtbot, {}, bibliotheek["tmp"], opened)
    assert window.active_kind is None
    window.edit_actions["secrets.json"].trigger()
    secrets = bibliotheek["tmp"] / "secrets.json"
    assert opened == [secrets] and secrets.exists()
    assert "Leeg sjabloon aangemaakt" in window.statusBar().currentMessage()
    secrets.write_text(json.dumps({"tmdb_api_key": "GEHEIM123"}), encoding="utf-8")
    window.edit_actions["secrets.json"].trigger()
    assert "GEHEIM123" not in window.statusBar().currentMessage()
    assert json.loads(secrets.read_text(encoding="utf-8")) == {"tmdb_api_key": "GEHEIM123"}  # niet overschreven


def test_instellingen_opnieuw_laden_leest_nieuwe_paden(qtbot, bibliotheek) -> None:
    window = _window(qtbot, {}, bibliotheek["tmp"])
    assert not window.buttons["films"].isEnabled()
    window._holder["media"] = {"films": (str(bibliotheek["films"]),)}
    window.act_reload.trigger()
    assert window.buttons["films"].isEnabled() and window.active_kind == "films"
    qtbot.waitUntil(lambda: window.pending_checks == 0)
    assert window.status_labels["films"].text() == "bereikbaar"


def test_load_sections_meldingen(tmp_path: Path) -> None:
    sections, message = load_sections(tmp_path / "config.json")
    assert [s.configured for s in sections] == [False, False, False] and "Geen config.json" in message
    (tmp_path / "config.json").write_text("{kapot", encoding="utf-8")
    _, message = load_sections(tmp_path / "config.json")
    assert "kan niet worden gebruikt" in message
    (tmp_path / "config.json").write_text(json.dumps({"media": {"3d": ["X"]}}), encoding="utf-8")
    sections, message = load_sections(tmp_path / "config.json")
    assert message == "" and sections[1].paths == ("X",)


def _tree(qtbot, kind: str, path: Path) -> LibraryTree:
    tree = LibraryTree(LibrarySection(kind, kind, (str(path),)), list_entries)
    qtbot.addWidget(tree)
    return tree


def test_boom_laadt_eerste_laag_en_dieper_bij_openklappen(qtbot, bibliotheek) -> None:
    tree = _tree(qtbot, "films", bibliotheek["films"])
    root = tree.model.item(0)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    assert _children(root) == ["Action (1983 - 2026)", "Drama"]
    assert tree.model.horizontalHeaderItem(0).text() == "Genres"

    genre = root.child(0)
    tree.tree.expand(genre.index())
    qtbot.waitUntil(lambda: genre.data(STATE_ROLE) == LOADED)
    assert _children(genre) == ["Heat (1995)"]  # alleen mappen, geen bestanden

    drama = root.child(1)
    tree.tree.expand(drama.index())
    qtbot.waitUntil(lambda: drama.data(STATE_ROLE) == LOADED)
    assert _children(drama) == ["(geen submappen)"]


def test_onbereikbare_hoofdmap_geeft_melding(qtbot, bibliotheek) -> None:
    tree = _tree(qtbot, "3d", bibliotheek["missing"])
    root = tree.model.item(0)
    qtbot.waitUntil(lambda: root.rowCount() == 1 and root.child(0).text().startswith("Kan map niet lezen"))


def test_verversen_behoudt_opengeklapte_mappen_en_selectie(qtbot, bibliotheek) -> None:
    tree = _tree(qtbot, "films", bibliotheek["films"])
    root = tree.model.item(0)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    genre = root.child(0)
    tree.tree.expand(genre.index())
    qtbot.waitUntil(lambda: genre.data(STATE_ROLE) == LOADED)
    tree.tree.setCurrentIndex(genre.child(0).index())
    selected = tree.selected_path()

    (bibliotheek["films"] / "Comedy").mkdir()
    tree.refresh()
    qtbot.waitUntil(lambda: tree.selected_path() == selected)
    root = tree.model.item(0)
    assert _children(root) == ["Action (1983 - 2026)", "Comedy", "Drama"]
    assert root.child(0).data(PATH_ROLE) == str(bibliotheek["films"] / "Action (1983 - 2026)")


def test_niveaunamen() -> None:
    assert level_name("films", 1) == "Genre"
    assert level_name("3d", 1) == "Film"
    assert level_name("series", 2) == "Seizoen"
    assert level_name("films", 5) == "Map"


def test_na_hernoemen_blijft_nieuwe_map_geselecteerd_en_terugdraaien(qtbot, bibliotheek) -> None:
    from media_tools.application.services.rename import RenameOp, RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(bibliotheek["tmp"] / "log.jsonl"))
    files = [EditableFile("config.json", bibliotheek["tmp"] / "config.json", write_config_template)]
    window = MainWindow(lambda: (library_sections({"films": (str(bibliotheek["films"]),)}), ""),
                        list_entries, files, lambda p: None, None, None, renamer)
    qtbot.addWidget(window)
    tree = window.trees["films"]
    root = tree.model.item(0)
    qtbot.waitUntil(lambda: root.data(STATE_ROLE) == LOADED)
    genre = root.child(0)
    tree.tree.expand(genre.index())
    qtbot.waitUntil(lambda: genre.data(STATE_ROLE) == LOADED)
    old = genre.child(0).data(PATH_ROLE)
    tree.tree.setCurrentIndex(genre.child(0).index())

    new = old.replace("Heat (1995)", "Heat (1995) [imdbid-tt0113277]")
    result = renamer.apply(renamer.prepare([RenameOp("map", old, new)])[0])
    assert result.ok
    window.detail.renamed.emit(old, new)
    qtbot.waitUntil(lambda: tree.selected_path() == new)

    window.confirm_undo = lambda ops: ops
    window.act_undo.trigger()
    qtbot.waitUntil(lambda: tree.selected_path() == old)
    assert Path(old).exists() and not Path(new).exists()
    assert renamer.last_undoable() is None
