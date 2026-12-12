"""Bibliotheekvenster: links de mappenboom van één bibliotheek, rechts de details van de selectie.

Alleen-lezen. De boom toont alleen mappen en leest een map pas als je hem openklapt; het lezen
gebeurt op de achtergrond, zodat een trage of onbereikbare netwerkschijf het venster niet bevriest.
"""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QAction, QKeySequence, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QFormLayout,
    QLabel,
    QMainWindow,
    QSplitter,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from media_tools.application.services.library import (
    FIRST_LEVEL_LABELS,
    FolderNode,
    LibrarySection,
    ListDir,
    child_folders,
)
from media_tools.ui.background import run_in_background

PATH_ROLE = Qt.ItemDataRole.UserRole + 1
STATE_ROLE = Qt.ItemDataRole.UserRole + 2
DEPTH_ROLE = Qt.ItemDataRole.UserRole + 3

UNLOADED, LOADING, LOADED, FAILED = "niet geladen", "laden", "geladen", "fout"
LOADING_TEXT = "laden…"

# Wat een map op een bepaalde diepte onder de hoofdmap is (1 = eerste laag).
LEVEL_NAMES = {
    "films": {1: "Genre", 2: "Film of collectie"},
    "3d": {1: "Film"},
    "series": {1: "Serie", 2: "Seizoen"},
}


def level_name(kind: str, depth: int) -> str:
    if depth == 0:
        return "Hoofdmap"
    return LEVEL_NAMES.get(kind, {}).get(depth, "Map")


class LibraryWindow(QMainWindow):
    def __init__(self, section: LibrarySection, listdir: ListDir, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.section = section
        self._listdir = listdir
        self._generation = 0  # verhoogd bij verversen: oude achtergrondresultaten worden genegeerd
        self._restore_expanded: set[str] = set()
        self._restore_selected: str | None = None

        self.setWindowTitle(f"Media-ID – {section.label}")
        self.resize(1400, 840)

        self.model = QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels([FIRST_LEVEL_LABELS.get(section.kind, "Mappen")])
        self.tree = QTreeView(self)
        self.tree.setModel(self.model)
        self.tree.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.tree.setUniformRowHeights(True)
        self.tree.expanded.connect(self._on_expanded)
        self.tree.selectionModel().currentChanged.connect(self._on_current_changed)

        self.detail = self._build_detail()

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.tree)
        splitter.addWidget(self.detail)
        splitter.setSizes([520, 880])
        self.setCentralWidget(splitter)

        menu = self.menuBar().addMenu("&Bestand")
        self.act_refresh = QAction("Ververs", self)
        self.act_refresh.setShortcut(QKeySequence(QKeySequence.StandardKey.Refresh))
        self.act_refresh.triggered.connect(self.refresh)
        act_close = QAction("Sluiten", self)
        act_close.setShortcut(QKeySequence(QKeySequence.StandardKey.Close))
        act_close.triggered.connect(self.close)
        menu.addAction(self.act_refresh)
        menu.addAction(act_close)
        toolbar = self.addToolBar("Werkbalk")
        toolbar.setMovable(False)
        toolbar.addAction(self.act_refresh)

        self.statusBar().showMessage(f"{section.label}: " + " | ".join(section.paths) if section.paths else "Geen pad in config.json")
        self._populate_roots()

    # --- opbouw ---------------------------------------------------------------------------

    def _build_detail(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        self.lbl_title = QLabel("Selecteer links een map", panel)
        font = self.lbl_title.font()
        font.setPointSize(font.pointSize() + 4)
        font.setBold(True)
        self.lbl_title.setFont(font)
        layout.addWidget(self.lbl_title)
        form = QFormLayout()
        self.lbl_level = QLabel("—", panel)
        self.lbl_path = QLabel("—", panel)
        self.lbl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_path.setWordWrap(True)
        form.addRow("Soort:", self.lbl_level)
        form.addRow("Pad:", self.lbl_path)
        layout.addLayout(form)
        note = QLabel("Status, ID's en keuzes volgen in een volgende stap. Er wordt niets gewijzigd.", panel)
        note.setStyleSheet("color: gray;")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        return panel

    def _make_folder_item(self, name: str, path: str, depth: int) -> QStandardItem:
        item = QStandardItem(name)
        item.setData(path, PATH_ROLE)
        item.setData(depth, DEPTH_ROLE)
        item.setData(UNLOADED, STATE_ROLE)
        item.setToolTip(path)
        # Plaatshouder zodat het pijltje verschijnt; de inhoud wordt pas bij openklappen gelezen.
        item.appendRow(QStandardItem(""))
        return item

    def _populate_roots(self) -> None:
        root = self.model.invisibleRootItem()
        for path in self.section.paths:
            item = self._make_folder_item(path, path, 0)
            root.appendRow(item)
            self.tree.expand(item.index())
            if path == self._restore_selected:
                self.tree.setCurrentIndex(item.index())
        if len(self.section.paths) == 0:
            empty = QStandardItem(f"Geen pad voor '{self.section.kind}' in config.json")
            empty.setEnabled(False)
            root.appendRow(empty)

    # --- laden ----------------------------------------------------------------------------

    def _on_expanded(self, index: QModelIndex) -> None:
        item = self.model.itemFromIndex(index)
        if item is None or item.data(STATE_ROLE) != UNLOADED:
            return
        item.setData(LOADING, STATE_ROLE)
        placeholder = item.child(0)
        if placeholder is not None:
            placeholder.setText(LOADING_TEXT)
        path = item.data(PATH_ROLE)
        generation = self._generation
        listdir = self._listdir
        run_in_background(
            lambda: child_folders(path, listdir),
            lambda folders: self._on_loaded(generation, path, folders),
            lambda exc: self._on_failed(generation, path, exc),
        )

    def _find_item(self, path: str) -> QStandardItem | None:
        stack = [self.model.invisibleRootItem()]
        while stack:
            parent = stack.pop()
            for row in range(parent.rowCount()):
                child = parent.child(row)
                if child is None:
                    continue
                if child.data(PATH_ROLE) == path:
                    return child
                if child.data(STATE_ROLE) == LOADED:
                    stack.append(child)
        return None

    def _on_loaded(self, generation: int, path: str, folders: list[FolderNode]) -> None:
        if generation != self._generation:
            return
        item = self._find_item(path)
        if item is None:
            return
        item.removeRows(0, item.rowCount())
        depth = item.data(DEPTH_ROLE) + 1
        to_expand = []
        for folder in folders:
            child = self._make_folder_item(folder.name, folder.path, depth)
            item.appendRow(child)
            if folder.path in self._restore_expanded:
                to_expand.append(child)
            if folder.path == self._restore_selected:
                self.tree.setCurrentIndex(child.index())
        item.setData(LOADED, STATE_ROLE)
        if not folders:
            empty = QStandardItem("(geen submappen)")
            empty.setEnabled(False)
            item.appendRow(empty)
        for child in to_expand:
            self.tree.expand(child.index())

    def _on_failed(self, generation: int, path: str, exc: Exception) -> None:
        if generation != self._generation:
            return
        item = self._find_item(path)
        if item is None:
            return
        reason = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
        item.removeRows(0, item.rowCount())
        error = QStandardItem(f"Kan map niet lezen: {reason}")
        error.setEnabled(False)
        item.appendRow(error)
        item.setData(FAILED, STATE_ROLE)

    # --- selectie en verversen --------------------------------------------------------------

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        item = self.model.itemFromIndex(current) if current.isValid() else None
        path = item.data(PATH_ROLE) if item is not None else None
        if not path:
            self.lbl_title.setText("Selecteer links een map")
            self.lbl_level.setText("—")
            self.lbl_path.setText("—")
            return
        self.lbl_title.setText(item.text())
        self.lbl_level.setText(level_name(self.section.kind, item.data(DEPTH_ROLE)))
        self.lbl_path.setText(path)

    def selected_path(self) -> str | None:
        index = self.tree.currentIndex()
        item = self.model.itemFromIndex(index) if index.isValid() else None
        return item.data(PATH_ROLE) if item is not None else None

    def _expanded_paths(self) -> set[str]:
        paths: set[str] = set()
        stack = [self.model.invisibleRootItem()]
        while stack:
            parent = stack.pop()
            for row in range(parent.rowCount()):
                child = parent.child(row)
                path = child.data(PATH_ROLE) if child is not None else None
                if path and self.tree.isExpanded(child.index()):
                    paths.add(path)
                    stack.append(child)
        return paths

    def refresh(self) -> None:
        """Lees de mappen opnieuw; opengeklapte mappen en de selectie blijven zo veel mogelijk behouden."""
        self._restore_expanded = self._expanded_paths()
        self._restore_selected = self.selected_path()
        self._generation += 1
        self.model.removeRows(0, self.model.rowCount())
        self._populate_roots()
