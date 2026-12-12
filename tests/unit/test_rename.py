"""Hernoemen: hercontrole, uitvoeren, terugzetten bij een fout, logboek en terugdraaien.

Alles in een tijdelijke map; nooit op een echte bibliotheek."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from media_tools.application.services.folder_details import (
    inspect_folder,
    rename_ops,
    rename_plan,
    subtitle_suffix,
)
from media_tools.application.services.rename import (
    RenameOp,
    RenameService,
    check,
    name_problems,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from media_tools.infrastructure.filesystem.renamer import (
    JsonlRenameLog,
    LocalFileSystem,
)


def _service(tmp_path: Path) -> RenameService:
    return RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log" / "rename-log.jsonl"))


def _film(tmp_path: Path, folder: str, *files: str) -> Path:
    path = tmp_path / "Films" / "Action" / folder
    path.mkdir(parents=True)
    for f in files:
        (path / f).write_bytes(b"x")
    return path


def _ops(path: Path, title="Atomic Blonde", year=2017, imdb="tt2406566", skip=()):
    details = inspect_folder("films", path.name, str(path), 2, list_entries)
    plan = rename_plan(details, title, year, imdb)
    return details, plan, rename_ops(details, plan, skip)


def test_ondertitel_achtervoegsel() -> None:
    assert subtitle_suffix("atomic.blonde.nl.forced.srt", "atomic.blonde") == ".nl.forced.srt"
    assert subtitle_suffix("atomic.blonde.SRT", "atomic.blonde") == ".srt"
    assert subtitle_suffix("andere.film.nl.srt", "atomic.blonde") is None
    assert subtitle_suffix("atomic.blonde2.nl.srt", "atomic.blonde") is None


def test_film_met_ondertitels_hernoemen_en_terugdraaien(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv", "atomic.blonde.nl.srt", "atomic.blonde.en.forced.srt", "los.srt")
    _details, plan, ops = _ops(path)
    assert [op.kind for op in ops] == ["bestand", "ondertitel", "ondertitel", "map"]  # map als laatste
    assert any("los.srt" in n for n in plan.notes)
    service = _service(tmp_path)
    prepared, problems = service.prepare(ops)
    assert problems == []
    result = service.apply(prepared)
    assert result.ok, result.summary()
    new = path.parent / "Atomic Blonde (2017) [imdbid-tt2406566]"
    assert sorted(os.listdir(new)) == sorted([
        "Atomic Blonde (2017) [imdbid-tt2406566].mkv",
        "Atomic Blonde (2017) [imdbid-tt2406566].nl.srt",
        "Atomic Blonde (2017) [imdbid-tt2406566].en.forced.srt",
        "los.srt",
    ])
    entry = service.last_undoable()
    assert entry is not None and entry["status"] == "ok" and len(entry["ops"]) == 4

    undo = service.undo(entry)
    assert undo.ok, undo.summary()
    assert path.exists() and sorted(os.listdir(path)) == sorted(
        ["atomic.blonde.mkv", "atomic.blonde.nl.srt", "atomic.blonde.en.forced.srt", "los.srt"])
    assert service.last_undoable() is None  # al teruggedraaid


def test_uitgevinkte_stap_wordt_overgeslagen(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv")
    _, _, ops = _ops(path, skip=[1])  # bestand niet hernoemen, alleen de map
    result = _service(tmp_path).apply(_service(tmp_path).prepare(ops)[0])
    assert result.ok and len(result.done) == 1
    assert (path.parent / "Atomic Blonde (2017) [imdbid-tt2406566]" / "atomic.blonde.mkv").exists()


def test_nooit_overschrijven(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv")
    (path.parent / "Atomic Blonde (2017) [imdbid-tt2406566]").mkdir()
    service = _service(tmp_path)
    prepared, problems = service.prepare(_ops(path)[2])
    assert any("bestaat al" in p for p in problems)
    result = service.apply(prepared)
    assert not result.ok and not result.done
    assert (path / "atomic.blonde.mkv").exists()  # niets gewijzigd
    assert service.log.entries() == []


def test_hercontrole_ziet_wijziging_na_voorbeeld(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv")
    service = _service(tmp_path)
    prepared, _ = service.prepare(_ops(path)[2])
    (path / "atomic.blonde.mkv").write_bytes(b"veel langer dan eerst")
    result = service.apply(prepared)
    assert not result.ok and any("gewijzigd sinds het voorbeeld" in p for p in result.problems)
    (path / "atomic.blonde.mkv").unlink()
    result = service.apply(prepared)
    assert any("bestaat niet meer" in p for p in result.problems)


class FailingFs(LocalFileSystem):
    def __init__(self, fail_on: int) -> None:
        self.calls = 0
        self.fail_on = fail_on

    def rename(self, src: str, dst: str) -> None:
        self.calls += 1
        if self.calls == self.fail_on:
            raise PermissionError(13, "geen toegang", src)
        super().rename(src, dst)


def test_fout_halverwege_zet_alles_terug(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.mkv", "atomic.blonde.nl.srt")
    service = RenameService(FailingFs(fail_on=3), JsonlRenameLog(tmp_path / "log.jsonl"))
    prepared, _ = service.prepare(_ops(path)[2])
    result = service.apply(prepared)
    assert not result.ok and result.rolled_back and not result.rollback_problems
    assert "teruggezet" in result.summary()
    assert sorted(os.listdir(path)) == ["atomic.blonde.mkv", "atomic.blonde.nl.srt"]
    assert service.log.entries()[-1]["status"] == "teruggezet"
    assert service.last_undoable() is None


def test_alleen_hoofdletters_anders(tmp_path: Path) -> None:
    path = _film(tmp_path, "heat (1995) [imdbid-tt0113277]", "x.mkv")
    service = _service(tmp_path)
    op = RenameOp("map", str(path), str(path.parent / "Heat (1995) [imdbid-tt0113277]"))
    prepared, problems = service.prepare([op])
    assert problems == []
    assert service.apply(prepared).ok
    assert os.listdir(path.parent) == ["Heat (1995) [imdbid-tt0113277]"]


def test_doel_bestaat_als_bestand_op_linux_niet_overschreven(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    with pytest.raises(FileExistsError):
        LocalFileSystem().rename(str(tmp_path / "a.txt"), str(tmp_path / "b.txt"))
    assert (tmp_path / "b.txt").read_text() == "b"


def test_naamcontrole_en_dubbele_doelen(tmp_path: Path) -> None:
    assert name_problems("Film: deel 2") and name_problems("Film.") and name_problems("CON.mkv")
    assert name_problems("Ballerina (2025) [imdbid-tt7181546].mkv") == []
    (tmp_path / "a").write_text("")
    (tmp_path / "b").write_text("")
    ops = [RenameOp("bestand", str(tmp_path / "a"), str(tmp_path / "c")), RenameOp("bestand", str(tmp_path / "b"), str(tmp_path / "c"))]
    assert any("dezelfde naam" in p for p in check(ops, LocalFileSystem()))


def test_windows_paden_splitsen() -> None:
    from media_tools.application.services.rename import join, name_of, parent_of

    p = r"\\RASNAS\Films-on-RasNas12\Action\Heat"
    assert name_of(p) == "Heat" and parent_of(p) == r"\\RASNAS\Films-on-RasNas12\Action"
    assert join(parent_of(p), "Heat (1995)") == r"\\RASNAS\Films-on-RasNas12\Action\Heat (1995)"
