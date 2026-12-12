"""Rechterpaneel: huidige naam, status, gegevens en naamvoorstel van de aangeklikte map.

Alleen-lezen. *Voorstel ophalen* zoekt op de achtergrond bij de providers; bij meerdere
mogelijkheden verschijnt een keuzelijst. *Hernoemen* toont alleen wat er zou veranderen.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_tools.application.services.folder_details import (
    FolderDetails,
    FolderType,
    Proposal,
    RenamePlan,
    proposed_name,
    rename_ops,
    rename_plan,
)
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.application.services.rename import RenameOp, RenameResult
from media_tools.application.services.series_details import (
    SeasonProposal,
    season_rename_ops,
    series_folder_block,
)
from media_tools.domain.folder_names import parse_folder_name
from media_tools.domain.models import Candidate, normalize_imdb_id
from media_tools.ui.background import run_in_background
from media_tools.ui.library_tree import FolderSelection
from media_tools.ui.rename_dialog import confirm_in_dialog

RED = "#c62828"
GREEN = "#2e7d32"
ORANGE = "#b26a00"
GREEN_BUTTON = f"QPushButton {{ background-color: {GREEN}; color: white; font-weight: bold; padding: 6px; }}"


@dataclass
class DetailServices:
    """Wat het paneel nodig heeft; alles wordt op de achtergrond aangeroepen (behalve ``choose``)."""

    inspect: Callable[[FolderSelection], FolderDetails]
    lookup: Callable[[FolderDetails], Proposal]
    choices: Callable[[Proposal], tuple[Candidate, ...]]
    confirm: Callable[[Proposal, Candidate], Proposal]
    # Toont de keuzelijst (UI-thread); ``None`` = niets gekozen. Vervangbaar in tests.
    choose: Callable[[QWidget, str, tuple[Candidate, ...]], Candidate | None] | None = None
    # Seizoensmap: serie + seizoen + afleveringen opzoeken (achtergrond).
    lookup_season: Callable[[FolderDetails], SeasonProposal] | None = None
    # Hernoemen: voorbeeld voorbereiden en uitvoeren (achtergrond). ``None`` = alleen voorbeeld tonen.
    prepare: Callable[[list[RenameOp]], tuple[list[RenameOp], list[str]]] | None = None
    apply: Callable[[list[RenameOp]], RenameResult] | None = None
    # Toont het voorbeeld met vinkjes (UI-thread); geeft de gekozen stappen of ``None``. Vervangbaar in tests.
    confirm_rename: Callable[..., list[RenameOp] | None] | None = None


class CandidateDialog(QDialog):
    """Keuzelijst met titel, jaar en IMDb-ID."""

    def __init__(self, parent: QWidget | None, title: str, candidates: tuple[Candidate, ...]) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Kies de juiste titel voor '{title}'")
        self.resize(640, 420)
        self.candidates = candidates
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Meerdere titels mogelijk. Kies de juiste (dubbelklik of 'Kiezen'):", self))
        self.table = QTableWidget(len(candidates), 3, self)
        self.table.setHorizontalHeaderLabels(["Titel", "Jaar", "IMDb-ID"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for row, c in enumerate(candidates):
            self.table.setItem(row, 0, QTableWidgetItem(c.title))
            self.table.setItem(row, 1, QTableWidgetItem("" if c.year is None else str(c.year)))
            self.table.setItem(row, 2, QTableWidgetItem(c.ids.imdb or ""))
        if candidates:
            self.table.selectRow(0)
        self.table.doubleClicked.connect(self.accept)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Kiezen")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Annuleren")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected(self) -> Candidate | None:
        rows = self.table.selectionModel().selectedRows()
        return self.candidates[rows[0].row()] if rows else None


def choose_in_dialog(parent: QWidget, title: str, candidates: tuple[Candidate, ...]) -> Candidate | None:
    dialog = CandidateDialog(parent, title, candidates)
    return dialog.selected() if dialog.exec() == QDialog.DialogCode.Accepted else None


def _colored(label: QLabel, text: str, color: str | None, bold: bool = True) -> None:
    label.setText(text)
    style = f"color: {color};" if color else ""
    label.setStyleSheet(style + (" font-weight: bold;" if bold else ""))


# Welke soorten nu echt hernoemd mogen worden (series volgen later).
EXECUTABLE_TYPES = (FolderType.MOVIE, FolderType.SERIES, FolderType.SEASON)


class DetailPanel(QWidget):
    renamed = Signal(str, str)  # oud pad, nieuw pad van de map (na een geslaagde hernoeming)

    def __init__(self, services: DetailServices | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.services = services
        self.details: FolderDetails | None = None
        self.proposal: Proposal | None = None
        self._token = 0  # verhoogd bij elke nieuwe selectie: oude achtergrondresultaten vervallen

        layout = QVBoxLayout(self)
        self.lbl_title = QLabel(self)
        font = self.lbl_title.font()
        font.setPointSize(font.pointSize() + 4)
        font.setBold(True)
        self.lbl_title.setFont(font)
        self.lbl_title.setWordWrap(True)
        layout.addWidget(self.lbl_title)

        form = QFormLayout()
        self.lbl_level = QLabel(self)
        self.lbl_current = QLabel(self)
        self.lbl_current.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_current.setWordWrap(True)
        self.lbl_status = QLabel(self)
        self.lbl_status.setWordWrap(True)
        self.lbl_media = QLabel(self)
        self.lbl_media.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_media.setWordWrap(True)
        self.ed_title = QLineEdit(self)
        self.ed_title.setPlaceholderText("Titel (uit de mapnaam of het voorstel)")
        self.ed_year = QLineEdit(self)
        self.ed_year.setPlaceholderText("Jaar")
        self.ed_imdb = QLineEdit(self)
        self.ed_imdb.setPlaceholderText("IMDb-ID (tt#######)")
        self.ed_proposal = QLineEdit(self)
        self.ed_proposal.setReadOnly(True)
        self.ed_proposal.setPlaceholderText("Voorgestelde nieuwe directorynaam")
        self.ed_media_proposal = QLineEdit(self)
        self.ed_media_proposal.setReadOnly(True)
        self.ed_media_proposal.setPlaceholderText("Voorgestelde nieuwe naam van het mediabestand")
        self.lbl_remark = QLabel(self)
        self.lbl_remark.setWordWrap(True)
        self.lbl_path = QLabel(self)
        self.lbl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setStyleSheet("color: gray;")
        form.addRow("Soort:", self.lbl_level)
        form.addRow("Huidige directorynaam:", self.lbl_current)
        form.addRow("Huidige naam mediabestand:", self.lbl_media)
        form.addRow("Status:", self.lbl_status)
        form.addRow("Titel:", self.ed_title)
        form.addRow("Jaar:", self.ed_year)
        form.addRow("IMDb ID:", self.ed_imdb)
        form.addRow("Voorstel directorynaam:", self.ed_proposal)
        form.addRow("Voorstel naam mediabestand:", self.ed_media_proposal)
        form.addRow("", self.lbl_remark)
        form.addRow("Pad:", self.lbl_path)
        layout.addLayout(form)
        self.episodes = QTableWidget(0, 3, self)
        self.episodes.setHorizontalHeaderLabels(["Huidige naam aflevering", "Voorstel naam aflevering", "Opmerking"])
        self.episodes.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.episodes.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        eh = self.episodes.horizontalHeader()
        eh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        eh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        eh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        layout.addWidget(self.episodes)
        self.season_proposal: SeasonProposal | None = None
        self._edits = (self.ed_title, self.ed_year, self.ed_imdb)
        for edit in self._edits:
            edit.textEdited.connect(self._update_proposal)

        self.btn_lookup = QPushButton("Voorstel ophalen", self)
        self.btn_lookup.clicked.connect(self.fetch_proposal)
        self.btn_rename = QPushButton("Hernoemen", self)
        self.btn_rename.clicked.connect(self.show_rename_preview)
        layout.addWidget(self.btn_lookup)
        layout.addWidget(self.btn_rename)
        self.lbl_note = QLabel("Hernoemen toont eerst een voorbeeld; pas na 'Hernoemen uitvoeren' wordt er iets gewijzigd.", self)
        self.lbl_note.setStyleSheet("color: gray;")
        self.lbl_note.setWordWrap(True)
        layout.addWidget(self.lbl_note)
        layout.addStretch(1)
        self.show_selection(None)

    # --- selectie ---------------------------------------------------------------------------

    def _reset(self) -> None:
        self.details = None
        self.proposal = None
        self.season_proposal = None
        self.episodes.setRowCount(0)
        for edit in (*self._edits, self.ed_proposal, self.ed_media_proposal):
            edit.clear()
        self.lbl_remark.clear()
        self.lbl_status.clear()
        self.lbl_current.clear()
        self.lbl_media.clear()
        self.lbl_level.clear()
        self.lbl_path.clear()

    def _is_season(self) -> bool:
        return self.details is not None and self.details.type is FolderType.SEASON

    def _set_editable(self, visible: bool) -> None:
        movie = visible and self.details is not None and self.details.type is FolderType.MOVIE
        season = visible and self._is_season()
        layout = self.layout().itemAt(1).layout()

        def show(widget, on: bool) -> None:
            widget.setVisible(on)
            label = layout.labelForField(widget)
            if label is not None:
                label.setVisible(on)

        for widget in (self.btn_lookup, self.btn_rename, self.lbl_note):
            widget.setVisible(visible)
        show(self.ed_proposal, visible)
        for widget in self._edits:
            show(widget, visible and not season)
        for widget in (self.lbl_media, self.ed_media_proposal):
            show(widget, movie)
        self.episodes.setVisible(season)

    def show_selection(self, selection: FolderSelection | None) -> None:
        self._token += 1
        self._reset()
        if selection is None:
            self.lbl_title.setText("Selecteer een map")
            self._set_editable(False)
            return
        self.lbl_title.setText(selection.name)
        self.lbl_level.setText(selection.level)
        self.lbl_path.setText(selection.path)
        _colored(self.lbl_current, selection.name, None)
        self._set_editable(False)
        if self.services is None:
            return
        self.lbl_status.setText("map lezen…")
        token = self._token
        inspect = self.services.inspect
        run_in_background(
            lambda: inspect(selection),
            lambda details: self._on_inspected(token, details),
            lambda exc: self._on_error(token, f"Kan map niet lezen: {getattr(exc, 'strerror', None) or exc}"),
        )

    def _on_error(self, token: int, message: str) -> None:
        if token != self._token:
            return
        _colored(self.lbl_status, message, RED)
        self._refresh_buttons(busy=False)

    def _on_inspected(self, token: int, details: FolderDetails) -> None:
        if token != self._token:
            return
        self.details = details
        if not details.can_propose:
            self._set_editable(False)
            text = {
                FolderType.GROUP: ("extra's of overige map" if details.library == "series"
                                   else "geen film: genre-, collectie- of hoofdmap (kies een film eronder)"),
            }.get(details.type, "")
            _colored(self.lbl_status, text, None, bold=False)
            return
        self.lbl_level.setText(details.type.value.capitalize())
        self._set_editable(True)
        if details.type is FolderType.MOVIE:
            media = "\n".join(details.video_files) or "(geen los videobestand)"
            mismatch = any("mediabestand" in p or "videobestanden" in p for p in details.problems)
            _colored(self.lbl_media, media, RED if mismatch else None, bold=False)
        else:
            self.lbl_media.setText("—")
        if details.complete:
            _colored(self.lbl_current, details.name, GREEN)
            what = "serie, seizoen, jaartal en ID's" if details.type is FolderType.SEASON else "titel, jaartal, IMDb-ID en mediabestand"
            _colored(self.lbl_status, f"✔ compleet ({what})", GREEN)
        else:
            _colored(self.lbl_current, details.name, RED)
            _colored(self.lbl_status, "⚠ incompleet: " + ", ".join(details.problems), RED)
        if details.type is FolderType.SEASON:
            self._fill_episodes(None)
            self._refresh_buttons(busy=False)
            return
        parsed = parse_folder_name(details.name)
        self.ed_title.setText(parsed.title)
        self.ed_year.setText("" if parsed.year is None else str(parsed.year))
        self.ed_imdb.setText(parsed.ids.imdb or "")
        self._update_proposal()

    # --- voorstel ---------------------------------------------------------------------------

    def _fields(self) -> tuple[str, int | None, str | None] | None:
        title = self.ed_title.text().strip()
        year_text = self.ed_year.text().strip()
        imdb_text = self.ed_imdb.text().strip()
        if not title:
            return None
        year = int(year_text) if year_text.isdigit() and len(year_text) == 4 else None
        imdb = normalize_imdb_id(imdb_text) if imdb_text else None
        return title, year, imdb

    def _update_proposal(self, *_args) -> None:
        fields = self._fields() if self.details is not None and self.details.can_propose else None
        if fields is None or self.proposal is None and not self._edited():
            self.ed_proposal.clear()
            self.ed_media_proposal.clear()
        else:
            self.ed_proposal.setText(proposed_name(self.details, *fields))
            plan = rename_plan(self.details, *fields)
            files = [step.new for step in plan.steps if step.what == "bestand"]
            self.ed_media_proposal.setText(files[0] if files else "")
            self.ed_media_proposal.setPlaceholderText(
                "; ".join(n for n in plan.notes if "videobestand" in n) or "Voorgestelde nieuwe naam van het mediabestand")
        self._refresh_buttons(busy=False)

    def _edited(self) -> bool:
        return any(edit.isModified() for edit in self._edits)

    def current_plan(self) -> RenamePlan | None:
        fields = self._fields()
        if self.details is None or not self.details.can_propose or fields is None or not self.ed_proposal.text():
            return None
        return rename_plan(self.details, *fields)

    def pending_ops(self) -> tuple[list[RenameOp], list[str]] | None:
        """De stappen die *Hernoemen* zou tonen (films, series en seizoenen op dezelfde manier)."""
        if self.details is None:
            return None
        if self._is_season():
            if self.season_proposal is None or not self.season_proposal.folder_name:
                return None
            return season_rename_ops(self.details, self.season_proposal)
        plan = self.current_plan()
        if plan is None:
            return None
        return rename_ops(self.details, plan), list(plan.notes)

    def _refresh_buttons(self, busy: bool) -> None:
        details = self.details
        can = details is not None and details.can_propose and self.services is not None
        self.btn_lookup.setEnabled(can and not busy)
        self.btn_lookup.setText("Voorstel ophalen…" if busy else "Voorstel ophalen")
        no_proposal = self.proposal is None and self.season_proposal is None
        highlight_lookup = can and not busy and not details.complete and no_proposal
        self.btn_lookup.setStyleSheet(GREEN_BUTTON if highlight_lookup else "")
        pending = self.pending_ops() if can else None
        rename_ready = pending is not None and any(op.changes for op in pending[0]) and not busy
        self.btn_rename.setEnabled(rename_ready)
        self.btn_rename.setStyleSheet(GREEN_BUTTON if rename_ready else "")

    def fetch_proposal(self) -> None:
        if self.details is None or self.services is None:
            return
        token = self._token
        details = self.details
        if details.type is FolderType.SEASON:
            if self.services.lookup_season is None:
                return
            lookup_season = self.services.lookup_season
            self.lbl_remark.setText("serie, seizoen en afleveringen opzoeken…")
            self.lbl_remark.setStyleSheet("")
            self._refresh_buttons(busy=True)
            run_in_background(
                lambda: lookup_season(details),
                lambda proposal: self._on_season(token, proposal),
                lambda exc: self._on_lookup_error(token, exc),
            )
            return
        lookup = self.services.lookup
        self.lbl_remark.setText("zoeken bij de providers…")
        self.lbl_remark.setStyleSheet("")
        self._refresh_buttons(busy=True)
        run_in_background(
            lambda: lookup(details),
            lambda proposal: self._on_proposal(token, proposal),
            lambda exc: self._on_lookup_error(token, exc),
        )

    def _on_lookup_error(self, token: int, exc: Exception) -> None:
        if token != self._token:
            return
        _colored(self.lbl_remark, f"Opzoeken mislukt: {exc}", RED, bold=False)
        self._refresh_buttons(busy=False)

    def _on_proposal(self, token: int, proposal: Proposal) -> None:
        if token != self._token:
            return
        if proposal.needs_choice and proposal.identification is not None:
            self.lbl_remark.setText("kandidaten ophalen…")
            choices = self.services.choices
            run_in_background(
                lambda: choices(proposal),
                lambda candidates: self._on_choices(token, proposal, candidates),
                lambda exc: self._on_lookup_error(token, exc),
            )
            return
        self._apply(proposal)

    def _on_choices(self, token: int, proposal: Proposal, candidates: tuple[Candidate, ...]) -> None:
        if token != self._token:
            return
        choose = self.services.choose or choose_in_dialog
        picked = choose(self, proposal.identification.title, candidates) if candidates else None
        if picked is None:
            _colored(self.lbl_remark, "Geen titel gekozen.", ORANGE, bold=False)
            self._refresh_buttons(busy=False)
            return
        self.lbl_remark.setText("gekozen titel aanvullen…")
        confirm = self.services.confirm
        run_in_background(
            lambda: confirm(proposal, picked),
            lambda done: self._on_proposal(token, done),
            lambda exc: self._on_lookup_error(token, exc),
        )

    def _apply(self, proposal: Proposal) -> None:
        if proposal.title is None:
            message = {
                ScanStatus.NOT_FOUND: "Niet gevonden bij de providers",
                ScanStatus.ERROR: "Providers niet bereikbaar",
            }.get(proposal.status, proposal.status.value)
            _colored(self.lbl_remark, message + (f" ({proposal.remark})" if proposal.remark else ""), RED, bold=False)
            self._refresh_buttons(busy=False)
            return
        self.proposal = proposal
        self.ed_title.setText(proposal.title)
        self.ed_year.setText("" if proposal.year is None else str(proposal.year))
        self.ed_imdb.setText(proposal.imdb or "")
        self._update_proposal()
        details = self.details
        same = self.ed_proposal.text() == details.name
        plan = self.current_plan()
        if same and plan is not None and not plan.has_changes and details.complete:
            _colored(self.lbl_current, details.name, GREEN)
            _colored(self.lbl_status, "✔ compleet en juist", GREEN)
        else:
            _colored(self.lbl_current, details.name, RED)
            if details.complete:
                _colored(self.lbl_status, "⚠ naam wijkt af van het voorstel", RED)
        color = ORANGE if proposal.status is not ScanStatus.OK else None
        self.lbl_remark.setText(f"{proposal.status.value}" + (f": {proposal.remark}" if proposal.remark else ""))
        self.lbl_remark.setStyleSheet(f"color: {color};" if color else "")

    # --- seizoen ------------------------------------------------------------------------------

    def _fill_episodes(self, proposal: SeasonProposal | None) -> None:
        details = self.details
        if proposal is None:
            rows = [(v, "", "") for v in details.video_files]
        else:
            rows = [(ep.video, ep.new or "", ep.remark if ep.new is None or ep.status is not ScanStatus.OK else "")
                    for ep in proposal.episodes]
        self.episodes.setRowCount(len(rows))
        for row, (old, new, remark) in enumerate(rows):
            current = QTableWidgetItem(old)
            if proposal is not None:
                ok = new == old
                current.setForeground(QColor(GREEN if ok else RED))
            current.setToolTip(old)
            self.episodes.setItem(row, 0, current)
            proposed = QTableWidgetItem(new if new != old else "(blijft gelijk)")
            proposed.setToolTip(new)
            self.episodes.setItem(row, 1, proposed)
            note = QTableWidgetItem(remark)
            note.setToolTip(remark)
            self.episodes.setItem(row, 2, note)

    def _on_season(self, token: int, proposal: SeasonProposal) -> None:
        if token != self._token:
            return
        details = self.details
        if not proposal.folder_name:
            _colored(self.lbl_remark, f"{proposal.status.value}: {proposal.remark}", RED, bold=False)
            self._refresh_buttons(busy=False)
            return
        self.season_proposal = proposal
        self.ed_proposal.setText(proposal.folder_name)
        self._fill_episodes(proposal)
        ops, _notes = season_rename_ops(details, proposal)
        all_named = all(ep.new is not None for ep in proposal.episodes)
        if not any(op.changes for op in ops) and all_named and details.complete:
            _colored(self.lbl_current, details.name, GREEN)
            _colored(self.lbl_status, "✔ compleet en juist (map en afleveringen)", GREEN)
        else:
            _colored(self.lbl_current, details.name, RED)
            wrong = sum(1 for ep in proposal.episodes if ep.new != ep.video)
            parts = list(details.problems) if not details.complete else []
            if proposal.folder_name != details.name and details.complete:
                parts.append("mapnaam wijkt af van het voorstel")
            if wrong:
                parts.append(f"{wrong} {'afleveringsnaam' if wrong == 1 else 'afleveringsnamen'} niet juist")
            _colored(self.lbl_status, "⚠ " + ", ".join(parts or ["niet volledig"]), RED)
        block = series_folder_block(details, proposal)
        if block:
            text = self.lbl_status.text()
            _colored(self.lbl_status, ("" if text.startswith("✔") else text + "\n") + "⛔ " + block, RED)
        info = f"Serie: {proposal.series_title} ({proposal.series_year or '?'})"
        if proposal.series_imdb:
            info += f" {proposal.series_imdb}"
        if proposal.tvdb_season:
            info += f"; TVDB-seizoen {proposal.tvdb_season}"
        if proposal.series_folder_name:
            info += f"\nVoorstel seriemap: {proposal.series_folder_name}"
        extra = "; ".join(n for n in (proposal.remark, *proposal.notes) if n)
        color = None if proposal.status is ScanStatus.OK else ORANGE
        _colored(self.lbl_remark, info + (f"\n{extra}" if extra else ""), color, bold=False)
        self._refresh_buttons(busy=False)

    # --- hernoemen ---------------------------------------------------------------------------

    def show_rename_preview(self) -> None:
        pending = self.pending_ops()
        if pending is None or self.services is None or self.details is None:
            return
        details = self.details
        ops, notes = pending
        can_execute = details.type in EXECUTABLE_TYPES and self.services.prepare is not None and self.services.apply is not None
        blocked = "" if can_execute else "Hernoemen is voor deze soort nog niet ingeschakeld: alleen een voorbeeld."
        if self._is_season() and self.season_proposal is not None:
            reason = series_folder_block(details, self.season_proposal)
            if reason:
                can_execute, blocked = False, reason[0].upper() + reason[1:] + "."
        token = self._token
        if self.services.prepare is None:
            self._confirm(token, details, notes, ops, [], False, blocked)
            return
        prepare = self.services.prepare
        run_in_background(
            lambda: prepare(ops),
            lambda res: self._confirm(token, details, notes, res[0], res[1], can_execute, blocked),
            lambda exc: self._on_lookup_error(token, exc),
        )

    def _confirm(self, token: int, details: FolderDetails, notes, ops: list[RenameOp], problems: list[str],
                 can_execute: bool, blocked: str = "") -> None:
        if token != self._token:
            return
        confirm = self.services.confirm_rename or confirm_in_dialog
        chosen = confirm(self, ops, notes, problems, can_execute, blocked_reason=blocked)
        if not chosen or not can_execute:
            return
        apply = self.services.apply
        self.lbl_remark.setText("hernoemen…")
        self.lbl_remark.setStyleSheet("")
        self._refresh_buttons(busy=True)
        self.btn_rename.setEnabled(False)
        run_in_background(
            lambda: apply(chosen),
            lambda result: self._on_renamed(token, details, result),
            lambda exc: self._on_lookup_error(token, exc),
        )

    def _on_renamed(self, token: int, details: FolderDetails, result: RenameResult) -> None:
        if token != self._token:
            return
        _colored(self.lbl_remark, result.summary(), GREEN if result.ok else RED, bold=not result.ok)
        self._refresh_buttons(busy=False)
        self.last_result = result
        if result.ok:
            folder = next((op for op in result.done if op.src == details.path), None)
            self.renamed.emit(details.path, folder.dst if folder else details.path)
