"""Hoofdvenster: links de bibliotheken, in het midden de mappenboom, rechts de details.

Alleen-lezen voor de media. Via het menu Instellingen open je ``config.json`` en ``secrets.json``
in een teksteditor; na opslaan lees je ze in met *Instellingen opnieuw laden*. Sleutelwaarden
worden nergens getoond of gelogd.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QLabel,
    QMainWindow,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from media_tools.application.services.library import (
    LibrarySection,
    ListDir,
    RootState,
    check_root,
)
from media_tools.application.services.rename import RenameService
from media_tools.ui.background import run_in_background
from media_tools.ui.detail_panel import DetailPanel, DetailServices
from media_tools.ui.library_tree import FolderSelection, LibraryTree
from media_tools.ui.rename_dialog import confirm_in_dialog

CHECKING = "controleren…"


@dataclass(frozen=True)
class EditableFile:
    """Een instellingenbestand dat via het menu in een editor wordt geopend."""

    label: str  # bijv. "config.json"
    path: Path
    create_template: Callable[[Path], bool]  # maakt een leeg sjabloon aan als het nog niet bestaat


SectionsLoader = Callable[[], tuple[list[LibrarySection], str]]  # (bibliotheken, melding over config.json)


def describe_states(section: LibrarySection, states: dict[str, RootState | None]) -> str:
    """Korte tekst onder de knop."""
    if not section.configured:
        return "geen pad in config.json"
    known = [states.get(p) for p in section.paths]
    if any(s is None for s in known):
        return CHECKING
    if len(known) == 1:
        state = known[0]
        return "bereikbaar" if state.available else f"niet bereikbaar: {state.reason}"
    ok = sum(1 for s in known if s.available)
    return f"{ok} van {len(known)} paden bereikbaar"


def describe_tooltip(section: LibrarySection, states: dict[str, RootState | None]) -> str:
    lines = []
    for path in section.paths:
        state = states.get(path)
        text = CHECKING if state is None else ("bereikbaar" if state.available else f"niet bereikbaar: {state.reason}")
        lines.append(f"{path}  –  {text}")
    return "\n".join(lines) or f"Vul media.{section.kind} in config.json"


class MainWindow(QMainWindow):
    def __init__(
        self,
        load_sections: SectionsLoader,
        listdir: ListDir,
        files: list[EditableFile],
        open_file: Callable[[Path], None],
        detail_services: DetailServices | None = None,
        on_reload: Callable[[], None] | None = None,
        renamer: RenameService | None = None,
    ) -> None:
        super().__init__()
        self._load_sections = load_sections
        self._listdir = listdir
        self._files = files
        self._open_file = open_file
        self._on_reload = on_reload
        self.renamer = renamer
        self._check_generation = 0
        self.sections: list[LibrarySection] = []
        self.states: dict[str, dict[str, RootState | None]] = {}
        self.buttons: dict[str, QPushButton] = {}
        self.status_labels: dict[str, QLabel] = {}
        self.trees: dict[str, LibraryTree] = {}
        self.active_kind: str | None = None
        self.pending_checks = 0

        self.setWindowTitle("Media-ID")
        self.resize(1400, 840)

        self.library_panel = QWidget(self)
        self._library_layout = QVBoxLayout(self.library_panel)
        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)
        self.stack = QStackedWidget(self)
        self.detail = DetailPanel(detail_services, self)
        self.detail.renamed.connect(self._on_renamed)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.library_panel)
        splitter.addWidget(self.stack)
        splitter.addWidget(self.detail)
        splitter.setSizes([220, 560, 620])
        splitter.setChildrenCollapsible(False)
        self.setCentralWidget(splitter)

        self._build_menus()
        self.reload_settings()

    # --- menu's -----------------------------------------------------------------------------

    def _on_renamed(self, old: str, new: str) -> None:
        tree = self.active_tree()
        if tree is not None:
            tree.refresh(moved=(old, new))
        self.statusBar().showMessage(f"Hernoemd: {new}")

    def undo_last_rename(self) -> None:
        if self.renamer is None:
            return
        entry = self.renamer.last_undoable()
        if entry is None:
            self.statusBar().showMessage("Er is geen hernoeming om terug te draaien.")
            return
        ops = self.renamer.undo_ops(entry)
        if self.confirm_undo(ops) is None:
            return
        renamer = self.renamer
        self.statusBar().showMessage("Terugdraaien…")
        run_in_background(lambda: renamer.undo(entry), self._on_undone,
                          lambda exc: self.statusBar().showMessage(f"Terugdraaien mislukt: {exc}"))

    def confirm_undo(self, ops):
        """Vraag bevestiging (vervangbaar in tests)."""
        return confirm_in_dialog(self, ops, (), [], True, title="Laatste hernoeming terugdraaien", checkable=False)

    def _on_undone(self, result) -> None:
        self.statusBar().showMessage(("Teruggedraaid: " if result.ok else "") + result.summary())
        if result.ok:
            folder = next((op for op in result.done if op.kind == "map"), None)
            for tree in self.trees.values():
                tree.refresh(moved=(folder.src, folder.dst) if folder else None)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&Bestand")
        self.act_refresh = QAction("Ververs", self)
        self.act_refresh.setShortcut(QKeySequence(QKeySequence.StandardKey.Refresh))
        self.act_refresh.triggered.connect(self.refresh)
        act_quit = QAction("Afsluiten", self)
        act_quit.setShortcut(QKeySequence(QKeySequence.StandardKey.Quit))
        act_quit.triggered.connect(self.close)
        file_menu.addAction(self.act_refresh)
        self.act_undo = QAction("Laatste hernoeming terugdraaien…", self)
        self.act_undo.triggered.connect(self.undo_last_rename)
        self.act_undo.setEnabled(self.renamer is not None)
        file_menu.addAction(self.act_undo)
        file_menu.addSeparator()
        file_menu.addAction(act_quit)

        settings_menu = self.menuBar().addMenu("&Instellingen")
        self.edit_actions: dict[str, QAction] = {}
        for editable in self._files:
            action = QAction(f"{editable.label} bewerken…", self)
            action.setToolTip(str(editable.path))
            action.triggered.connect(lambda _checked=False, f=editable: self.edit_file(f))
            settings_menu.addAction(action)
            self.edit_actions[editable.label] = action
        settings_menu.addSeparator()
        self.act_reload = QAction("Instellingen opnieuw laden", self)
        self.act_reload.triggered.connect(self.reload_settings)
        settings_menu.addAction(self.act_reload)

        toolbar = self.addToolBar("Werkbalk")
        toolbar.setMovable(False)
        toolbar.addAction(self.act_refresh)
        toolbar.addAction(self.act_reload)

    def edit_file(self, editable: EditableFile) -> None:
        created = editable.create_template(editable.path)
        try:
            self._open_file(editable.path)
        except OSError as exc:
            self.statusBar().showMessage(f"Kan {editable.label} niet openen: {exc.strerror or exc}")
            return
        prefix = "Leeg sjabloon aangemaakt en geopend" if created else "Geopend"
        self.statusBar().showMessage(f"{prefix}: {editable.path}. Na opslaan: Instellingen > Instellingen opnieuw laden.")

    # --- bibliotheken -----------------------------------------------------------------------

    def reload_settings(self) -> None:
        """Lees config.json opnieuw en bouw knoppen en bomen opnieuw op."""
        if self._on_reload is not None and self.sections:
            self._on_reload()  # bijv. sleutels opnieuw inlezen bij de volgende opvraging
        sections, message = self._load_sections()
        previous = self.active_kind
        self._clear_libraries()
        self.sections = sections
        self.states = {s.kind: {p: None for p in s.paths} for s in sections}

        intro = QLabel("Bibliotheken", self.library_panel)
        font = intro.font()
        font.setBold(True)
        intro.setFont(font)
        self._library_layout.addWidget(intro)
        if message:
            warning = QLabel(message, self.library_panel)
            warning.setStyleSheet("color: #b00020;")
            warning.setWordWrap(True)
            self._library_layout.addWidget(warning)
            self.config_warning = warning
        else:
            self.config_warning = None
        for section in sections:
            button = QPushButton(section.label, self.library_panel)
            button.setCheckable(True)
            button.setMinimumHeight(48)
            bfont = button.font()
            bfont.setPointSize(bfont.pointSize() + 3)
            bfont.setBold(True)
            button.setFont(bfont)
            button.setEnabled(section.configured)
            button.clicked.connect(lambda _checked=False, kind=section.kind: self.show_library(kind))
            self.button_group.addButton(button)
            label = QLabel(self.library_panel)
            label.setStyleSheet("color: gray;")
            label.setWordWrap(True)
            self._library_layout.addWidget(button)
            self._library_layout.addWidget(label)
            self.buttons[section.kind] = button
            self.status_labels[section.kind] = label
            self._update_status(section)
        self._library_layout.addStretch(1)

        self._check_generation += 1
        generation = self._check_generation
        self.pending_checks = sum(len(s.paths) for s in sections)
        for section in sections:
            for path in section.paths:
                run_in_background(
                    lambda path=path: check_root(path, self._listdir),
                    lambda state, kind=section.kind: self._on_checked(generation, kind, state),
                )

        configured = [s.kind for s in sections if s.configured]
        target = previous if previous in configured else (configured[0] if configured else None)
        if target:
            self.show_library(target)
        else:
            self.active_kind = None
            self.detail.show_selection(None)
            self.statusBar().showMessage("Geen bibliotheekpaden ingesteld: Instellingen > config.json bewerken…")

    def _clear_libraries(self) -> None:
        for button in list(self.button_group.buttons()):
            self.button_group.removeButton(button)
        while self._library_layout.count():
            item = self._library_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for tree in self.trees.values():
            self.stack.removeWidget(tree)
            tree.deleteLater()
        self.buttons.clear()
        self.status_labels.clear()
        self.trees.clear()

    def _section(self, kind: str) -> LibrarySection:
        return next(s for s in self.sections if s.kind == kind)

    def _update_status(self, section: LibrarySection) -> None:
        states = self.states[section.kind]
        label = self.status_labels[section.kind]
        label.setText(describe_states(section, states))
        tooltip = describe_tooltip(section, states)
        label.setToolTip(tooltip)
        self.buttons[section.kind].setToolTip(tooltip)

    def _on_checked(self, generation: int, kind: str, state: RootState) -> None:
        if generation != self._check_generation:
            return
        self.states[kind][state.path] = state
        self._update_status(self._section(kind))
        self.pending_checks -= 1

    def show_library(self, kind: str) -> LibraryTree:
        section = self._section(kind)
        tree = self.trees.get(kind)
        if tree is None:
            tree = LibraryTree(section, self._listdir, self.stack)
            tree.selection_changed.connect(lambda sel, k=kind: self._on_selection(k, sel))
            self.trees[kind] = tree
            self.stack.addWidget(tree)
        self.stack.setCurrentWidget(tree)
        self.buttons[kind].setChecked(True)
        self.active_kind = kind
        self.detail.show_selection(tree.current_selection())
        self.statusBar().showMessage(f"{section.label}: " + " | ".join(section.paths))
        return tree

    def _on_selection(self, kind: str, selection: FolderSelection | None) -> None:
        if kind == self.active_kind:
            self.detail.show_selection(selection)

    def active_tree(self) -> LibraryTree | None:
        return self.trees.get(self.active_kind) if self.active_kind else None

    def refresh(self) -> None:
        tree = self.active_tree()
        if tree is not None:
            tree.refresh()
