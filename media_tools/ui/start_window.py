"""Startvenster: de drie bibliotheken (Films, 3D, Series) uit config.json.

Per bibliotheek een knop en per pad of het bereikbaar is. Een klik opent het bibliotheekvenster
(één venster per bibliotheek; nogmaals klikken haalt het bestaande venster naar voren).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from media_tools.application.services.library import (
    LibrarySection,
    ListDir,
    RootState,
    check_root,
)
from media_tools.ui.background import run_in_background
from media_tools.ui.library_window import LibraryWindow

CHECKING = "controleren…"


def describe_states(section: LibrarySection, states: dict[str, RootState | None]) -> str:
    if not section.configured:
        return f"Geen pad in config.json (media.{section.kind})"
    lines = []
    for path in section.paths:
        state = states.get(path)
        if state is None:
            lines.append(f"{path}  –  {CHECKING}")
        elif state.available:
            lines.append(f"{path}  –  bereikbaar")
        else:
            lines.append(f"{path}  –  niet bereikbaar: {state.reason}")
    return "\n".join(lines)


class StartWindow(QMainWindow):
    def __init__(self, sections: list[LibrarySection], listdir: ListDir, config_message: str = "") -> None:
        super().__init__()
        self.sections = sections
        self._listdir = listdir
        self.windows: dict[str, LibraryWindow] = {}
        self.buttons: dict[str, QPushButton] = {}
        self.status_labels: dict[str, QLabel] = {}
        self.states: dict[str, dict[str, RootState | None]] = {s.kind: {p: None for p in s.paths} for s in sections}

        self.setWindowTitle("Media-ID")
        self.resize(720, 360)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        intro = QLabel("Kies een bibliotheek. Er wordt niets gewijzigd (alleen-lezen).", central)
        layout.addWidget(intro)
        if config_message:
            self.config_label = QLabel(config_message, central)
            self.config_label.setStyleSheet("color: #b00020;")
            self.config_label.setWordWrap(True)
            layout.addWidget(self.config_label)

        grid = QGridLayout()
        for row, section in enumerate(sections):
            button = QPushButton(section.label, central)
            button.setMinimumSize(160, 56)
            font = button.font()
            font.setPointSize(font.pointSize() + 3)
            font.setBold(True)
            button.setFont(font)
            button.setEnabled(section.configured)
            button.clicked.connect(lambda _checked=False, kind=section.kind: self.open_library(kind))
            label = QLabel(describe_states(section, self.states[section.kind]), central)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(button, row, 0)
            grid.addWidget(label, row, 1)
            self.buttons[section.kind] = button
            self.status_labels[section.kind] = label
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Bibliotheekmappen worden gecontroleerd…")

        self._pending = sum(len(s.paths) for s in sections)
        if self._pending == 0:
            self.statusBar().showMessage("Geen bibliotheekpaden ingesteld; vul media in config.json")
        for section in sections:
            for path in section.paths:
                run_in_background(
                    lambda path=path: check_root(path, listdir),
                    lambda state, kind=section.kind: self._on_checked(kind, state),
                )

    def _on_checked(self, kind: str, state: RootState) -> None:
        self.states[kind][state.path] = state
        section = next(s for s in self.sections if s.kind == kind)
        self.status_labels[kind].setText(describe_states(section, self.states[kind]))
        self._pending -= 1
        if self._pending == 0:
            self.statusBar().showMessage("Klaar")

    def open_library(self, kind: str) -> LibraryWindow:
        window = self.windows.get(kind)
        if window is None:
            section = next(s for s in self.sections if s.kind == kind)
            window = LibraryWindow(section, self._listdir)
            self.windows[kind] = window
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    def closeEvent(self, event) -> None:
        for window in self.windows.values():
            window.close()
        super().closeEvent(event)
