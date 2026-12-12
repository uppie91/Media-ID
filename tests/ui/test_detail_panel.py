"""Detailpaneel: naamkleur, knoppen, voorstel, keuzelijst en hernoemvoorbeeld (nep-diensten)."""

from __future__ import annotations

from pathlib import Path

import pytest

from media_tools.application.services import folder_details as fd
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.domain.models import Candidate, MediaKind, ProviderIds, ProviderName
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from media_tools.ui.detail_panel import (
    GREEN,
    GREEN_BUTTON,
    RED,
    DetailPanel,
    DetailServices,
)
from media_tools.ui.library_tree import FolderSelection

pytestmark = pytest.mark.ui


class FakeIdentification:
    title = "Atomic Blonde"
    year = None
    kind = MediaKind.MOVIE


def _cand(title, year, imdb):
    return Candidate(ProviderName.TMDB, MediaKind.MOVIE, title, year, ProviderIds(imdb=imdb))


CANDIDATES = (_cand("Atomic Blonde", 2017, "tt2406566"), _cand("Atomic Blonde: Spymaster", 2017, "tt7395968"))


def _panel(qtbot, proposal: fd.Proposal, picked: list, previews: list, renamer=None, accept: bool = False) -> DetailPanel:
    def choose(_parent, title, candidates):
        picked.append((title, candidates))
        return candidates[0]

    services = DetailServices(
        inspect=lambda sel: fd.inspect_folder(sel.kind, sel.name, sel.path, sel.depth, list_entries),
        lookup=lambda details: proposal,
        choices=lambda p: CANDIDATES,
        confirm=lambda p, c: fd.Proposal(ScanStatus.OK, c.title, c.year, c.ids.imdb, "gekozen uit keuzelijst"),
        choose=choose,
        prepare=renamer.prepare if renamer else None,
        apply=renamer.apply if renamer else None,
        confirm_rename=lambda _parent, ops, notes, problems, can_execute, **kw: (
            previews.append((ops, problems, can_execute)) or (ops if accept else None)),
    )
    panel = DetailPanel(services)
    qtbot.addWidget(panel)
    return panel


def _film(tmp_path: Path, name: str, video: str) -> FolderSelection:
    path = tmp_path / "Action" / name
    path.mkdir(parents=True)
    (path / video).write_bytes(b"")
    return FolderSelection("films", name, str(path), 2)


def test_incomplete_naam_rood_en_voorstel_knop_groen(qtbot, tmp_path) -> None:
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    panel.show_selection(_film(tmp_path, "Atomic Blonde", "ab.mkv"))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert RED in panel.lbl_current.styleSheet()
    assert "incompleet" in panel.lbl_status.text()
    assert panel.ed_title.text() == "Atomic Blonde"
    assert panel.btn_lookup.styleSheet() == GREEN_BUTTON
    assert not panel.btn_rename.isEnabled()


def test_complete_naam_groen(qtbot, tmp_path) -> None:
    name = "Ballerina (2025) [imdbid-tt7181546]"
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    panel.show_selection(_film(tmp_path, name, name + ".mkv"))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert GREEN in panel.lbl_current.styleSheet() and "compleet" in panel.lbl_status.text()
    assert panel.btn_lookup.styleSheet() == ""  # geen actie nodig, wel mogelijk
    assert panel.btn_lookup.isEnabled() and not panel.btn_rename.isEnabled()


def test_mediabestand_met_andere_naam_maakt_naam_rood(qtbot, tmp_path) -> None:
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    panel.show_selection(_film(tmp_path, "Ballerina (2025) [imdbid-tt7181546]", "ballerina.mkv"))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert RED in panel.lbl_current.styleSheet() and "mediabestand" in panel.lbl_status.text()


def test_keuzelijst_vult_voorstel_en_hernoemen_toont_alleen_voorbeeld(qtbot, tmp_path) -> None:
    picked: list = []
    previews: list = []
    choice = fd.Proposal(ScanStatus.CHOICE, remark="2 kandidaten", identification=FakeIdentification())
    panel = _panel(qtbot, choice, picked, previews)
    selection = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv")
    panel.show_selection(selection)
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.ed_proposal.text() != "")
    assert picked and picked[0][1] == CANDIDATES
    assert panel.ed_year.text() == "2017" and panel.ed_imdb.text() == "tt2406566"
    assert panel.ed_proposal.text() == "Atomic Blonde (2017) [imdbid-tt2406566]"
    assert panel.ed_media_proposal.text() == "Atomic Blonde (2017) [imdbid-tt2406566].mkv"
    form = panel.layout().itemAt(1).layout()
    assert form.labelForField(panel.ed_media_proposal).text() == "Voorstel naam mediabestand:"
    assert form.labelForField(panel.lbl_current).text() == "Huidige directorynaam:"
    assert panel.btn_rename.isEnabled() and panel.btn_rename.styleSheet() == GREEN_BUTTON

    panel.btn_rename.click()
    ops, _problems, can_execute = previews[0]
    assert [Path(op.dst).name for op in ops] == ["Atomic Blonde (2017) [imdbid-tt2406566].mkv", "Atomic Blonde (2017) [imdbid-tt2406566]"]
    assert not can_execute  # zonder hernoemdienst alleen een voorbeeld
    assert Path(selection.path).exists()  # niets hernoemd


def test_juiste_naam_na_voorstel_blijft_groen(qtbot, tmp_path) -> None:
    name = "Ballerina (2025) [imdbid-tt7181546]"
    panel = _panel(qtbot, fd.Proposal(ScanStatus.OK, "Ballerina", 2025, "tt7181546"), [], [])
    panel.show_selection(_film(tmp_path, name, name + ".mkv"))
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.proposal is not None)
    assert panel.lbl_status.text() == "✔ compleet en juist"
    assert not panel.btn_rename.isEnabled()


def test_genre_toont_geen_voorstel(qtbot, tmp_path) -> None:
    (tmp_path / "Action" / "Heat (1995)").mkdir(parents=True)
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    panel.show_selection(FolderSelection("films", "Action", str(tmp_path / "Action"), 1))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert panel.btn_lookup.isHidden() and "genre" in panel.lbl_status.text()


def test_handmatig_jaar_aanpassen_werkt_voorstel_bij(qtbot, tmp_path) -> None:
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    panel.show_selection(_film(tmp_path, "Heat", "heat.mkv"))
    qtbot.waitUntil(lambda: panel.details is not None)
    qtbot.keyClicks(panel.ed_year, "1995")
    assert panel.ed_proposal.text() == "Heat (1995)"
    assert panel.btn_rename.isEnabled()


def test_keuzedialoog_toont_titel_jaar_imdb(qtbot) -> None:
    from media_tools.ui.detail_panel import CandidateDialog

    dialog = CandidateDialog(None, "Atomic Blonde", CANDIDATES)
    qtbot.addWidget(dialog)
    assert [dialog.table.horizontalHeaderItem(i).text() for i in range(3)] == ["Titel", "Jaar", "IMDb-ID"]
    assert dialog.table.item(1, 2).text() == "tt7395968"
    dialog.table.selectRow(1)
    assert dialog.selected() is CANDIDATES[1]


def test_serie_toont_geen_mediabestandvelden(qtbot, tmp_path) -> None:
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], [])
    (tmp_path / "Bones (2005)").mkdir()
    panel.show_selection(FolderSelection("series", "Bones (2005)", str(tmp_path / "Bones (2005)"), 1))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert panel.ed_media_proposal.isHidden() and panel.lbl_media.isHidden()
    assert not panel.ed_proposal.isHidden()


def test_hernoemen_uitvoeren_na_bevestiging(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    previews: list = []
    panel = _panel(qtbot, fd.Proposal(ScanStatus.OK, "Atomic Blonde", 2017, "tt2406566"), [], previews, renamer, accept=True)
    selection = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv")
    (Path(selection.path) / "atomic.blonde.nl.srt").write_bytes(b"")
    panel.show_selection(selection)
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.proposal is not None)
    with qtbot.waitSignal(panel.renamed, timeout=3000) as signal:
        panel.btn_rename.click()
    _ops, problems, can_execute = previews[0]
    assert can_execute and problems == []
    old, new = signal.args
    assert old == selection.path and Path(new).name == "Atomic Blonde (2017) [imdbid-tt2406566]"
    assert sorted(p.name for p in Path(new).iterdir()) == [
        "Atomic Blonde (2017) [imdbid-tt2406566].mkv", "Atomic Blonde (2017) [imdbid-tt2406566].nl.srt"]
    assert renamer.last_undoable() is not None


def test_annuleren_wijzigt_niets(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    previews: list = []
    panel = _panel(qtbot, fd.Proposal(ScanStatus.OK, "Heat", 1995, "tt0113277"), [], previews, renamer, accept=False)
    selection = _film(tmp_path, "Heat", "heat.mkv")
    panel.show_selection(selection)
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.proposal is not None)
    panel.btn_rename.click()
    qtbot.waitUntil(lambda: len(previews) == 1)
    assert Path(selection.path, "heat.mkv").exists() and renamer.log.entries() == []


def test_seriemap_echt_hernoemen(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    previews: list = []
    panel = _panel(qtbot, fd.Proposal(ScanStatus.OK, "Bones", 2005, "tt0460627"), [], previews, renamer, accept=True)
    (tmp_path / "Bones (2005)").mkdir()
    panel.show_selection(FolderSelection("series", "Bones (2005)", str(tmp_path / "Bones (2005)"), 1))
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.proposal is not None)
    panel.btn_rename.click()
    qtbot.waitUntil(lambda: len(previews) == 1)
    assert previews[0][2] is True
    qtbot.waitUntil(lambda: (tmp_path / "Bones (2005) [imdbid-tt0460627]").exists())
    assert not (tmp_path / "Bones (2005)").exists()


def test_renamedialog_vinkjes(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameOp
    from media_tools.ui.rename_dialog import RenameDialog

    ops = [RenameOp("bestand", str(tmp_path / "a.mkv"), str(tmp_path / "b.mkv")), RenameOp("map", str(tmp_path), str(tmp_path) + "-nieuw")]
    dialog = RenameDialog(None, ops, ["let op"], [])
    qtbot.addWidget(dialog)
    assert dialog.btn_execute.isEnabled()
    from PySide6.QtCore import Qt

    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert [op.selected for op in dialog.selected_ops()] == [False, True]
    dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not dialog.btn_execute.isEnabled()
    blocked = RenameDialog(None, ops, [], ["'b.mkv' bestaat al"])
    qtbot.addWidget(blocked)
    assert not blocked.btn_execute.isEnabled()


def test_seizoensmap_voorstel_met_afleveringen_alleen_voorbeeld(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameService
    from media_tools.application.services.series_details import (
        EpisodeProposal,
        SeasonProposal,
    )
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    season_dir = tmp_path / "Bones (2005)" / "Season 1"
    season_dir.mkdir(parents=True)
    (season_dir / "bones.s01e01.mkv").write_bytes(b"")
    (season_dir / "bones.s01e01.nl.srt").write_bytes(b"")
    new_ep = "Bones - S01E01 - Pilot - (2005) - [imdbid-tt0756254] - [tvdbep-305813].mkv"
    proposal = SeasonProposal(
        ScanStatus.OK, "", "Bones", 2005, "tt0460627", 1, 2005, 12345,
        "Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]",
        "Bones (2005) [imdbid-tt0460627]",
        (EpisodeProposal("bones.s01e01.mkv", new_ep, ScanStatus.OK, "", (("bones.s01e01.nl.srt", new_ep[:-4] + ".nl.srt"),)),),
    )
    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    previews: list = []
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], previews, renamer, accept=True)
    panel.services.lookup_season = lambda details: proposal
    panel.show_selection(FolderSelection("series", "Season 1", str(season_dir), 2))
    qtbot.waitUntil(lambda: panel.details is not None)
    assert not panel.episodes.isHidden() and panel.ed_title.isHidden()
    assert RED in panel.lbl_current.styleSheet() and panel.btn_lookup.styleSheet() == GREEN_BUTTON
    assert panel.episodes.item(0, 0).text() == "bones.s01e01.mkv"

    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.season_proposal is not None)
    assert panel.ed_proposal.text() == "Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]"
    assert panel.episodes.item(0, 1).text() == new_ep
    assert "afleveringsnaam niet juist" in panel.lbl_status.text()
    assert "hernoem eerst de seriemap" in panel.lbl_status.text()
    assert "Voorstel seriemap: Bones (2005) [imdbid-tt0460627]" in panel.lbl_remark.text()
    assert panel.btn_rename.isEnabled()

    panel.btn_rename.click()
    qtbot.waitUntil(lambda: len(previews) == 1)
    ops, problems, can_execute = previews[0]
    assert [op.kind for op in ops] == ["aflevering", "ondertitel", "seizoen"] and problems == []
    assert can_execute is False  # seriemap nog niet in orde: alleen voorbeeld
    assert (season_dir / "bones.s01e01.mkv").exists() and renamer.log.entries() == []


def test_seizoen_uitvoerbaar_als_seriemap_in_orde_is(qtbot, tmp_path) -> None:
    from media_tools.application.services.rename import RenameService
    from media_tools.application.services.series_details import (
        EpisodeProposal,
        SeasonProposal,
    )
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    serie = "Bones (2005) [imdbid-tt0460627]"
    season_dir = tmp_path / serie / "Season 1"
    season_dir.mkdir(parents=True)
    (season_dir / "bones.s01e01.mkv").write_bytes(b"")
    new_ep = "Bones - S01E01 - Pilot - (2005) - [imdbid-tt0756254] - [tvdbep-305813].mkv"
    new_season = "Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]"
    proposal = SeasonProposal(
        ScanStatus.OK, "", "Bones", 2005, "tt0460627", 1, 2005, 12345, new_season, serie,
        (EpisodeProposal("bones.s01e01.mkv", new_ep, ScanStatus.OK, "", ()),),
    )
    renamer = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    previews: list = []
    panel = _panel(qtbot, fd.Proposal(ScanStatus.NOT_FOUND), [], previews, renamer, accept=True)
    panel.services.lookup_season = lambda details: proposal
    panel.show_selection(FolderSelection("series", "Season 1", str(season_dir), 2))
    qtbot.waitUntil(lambda: panel.details is not None)
    panel.btn_lookup.click()
    qtbot.waitUntil(lambda: panel.season_proposal is not None)
    assert "seriemap" not in panel.lbl_status.text()
    panel.btn_rename.click()
    qtbot.waitUntil(lambda: len(previews) == 1)
    assert previews[0][2] is True
    qtbot.waitUntil(lambda: (tmp_path / serie / new_season / new_ep).exists())
