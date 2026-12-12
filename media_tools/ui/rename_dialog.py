"""Voorbeeld van een hernoemactie met vinkjes per stap, en bevestigen.

Gebruikt voor films/3D, voor het terugdraaien, en straks ongewijzigd voor series.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_tools.application.services.rename import RenameOp, name_of

RED = "#c62828"


class RenameDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        ops: list[RenameOp],
        notes: tuple[str, ...] | list[str] = (),
        problems: list[str] | None = None,
        can_execute: bool = True,
        title: str = "Hernoemen",
        checkable: bool = True,
        blocked_reason: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 360)
        self.ops = ops
        problems = problems or []
        layout = QVBoxLayout(self)
        intro = QLabel("Controleer de nieuwe namen. Vink uit wat niet moet worden hernoemd." if checkable
                       else "Deze namen worden teruggezet:", self)
        layout.addWidget(intro)

        self.table = QTableWidget(len(ops), 3, self)
        self.table.setHorizontalHeaderLabels(["Soort", "Huidige naam", "Nieuwe naam"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for row, op in enumerate(ops):
            kind = QTableWidgetItem(op.kind)
            if op.changes and checkable:
                kind.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                kind.setCheckState(Qt.CheckState.Checked if op.selected else Qt.CheckState.Unchecked)
            else:
                kind.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(row, 0, kind)
            self.table.setItem(row, 1, QTableWidgetItem(name_of(op.src)))
            self.table.setItem(row, 2, QTableWidgetItem(name_of(op.dst) if op.changes else "(blijft gelijk)"))
        self.table.itemChanged.connect(self._update_button)
        layout.addWidget(self.table)

        for note in notes:
            layout.addWidget(QLabel("• " + note, self))
        if problems:
            warning = QLabel("Kan niet hernoemen:\n" + "\n".join("• " + p for p in problems), self)
            warning.setStyleSheet(f"color: {RED};")
            warning.setWordWrap(True)
            layout.addWidget(warning)
        if not can_execute and blocked_reason:
            blocked = QLabel(blocked_reason, self)
            blocked.setStyleSheet(f"color: {RED}; font-weight: bold;")
            layout.addWidget(blocked)

        self.buttons = QDialogButtonBox(self)
        self.btn_execute = self.buttons.addButton(
            "Hernoemen uitvoeren" if checkable else "Terugdraaien", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = self.buttons.addButton("Annuleren" if can_execute else "Sluiten", QDialogButtonBox.ButtonRole.RejectRole)
        cancel.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._allowed = can_execute and not problems
        self.btn_execute.setVisible(can_execute)
        self._update_button()

    def selected_ops(self) -> list[RenameOp]:
        out = []
        for row, op in enumerate(self.ops):
            item = self.table.item(row, 0)
            checked = item.checkState() == Qt.CheckState.Checked if item.flags() & Qt.ItemFlag.ItemIsUserCheckable else op.selected
            out.append(replace(op, selected=checked))
        return out

    def _update_button(self, *_args) -> None:
        any_selected = any(op.selected and op.changes for op in self.selected_ops())
        self.btn_execute.setEnabled(self._allowed and any_selected)


def confirm_in_dialog(parent: QWidget, ops: list[RenameOp], notes, problems, can_execute: bool, **kwargs) -> list[RenameOp] | None:
    """Toon het voorbeeld; geeft de (eventueel uitgevinkte) stappen terug, of ``None`` bij annuleren."""
    dialog = RenameDialog(parent, ops, notes, problems, can_execute, **kwargs)
    return dialog.selected_ops() if dialog.exec() == QDialog.DialogCode.Accepted else None
