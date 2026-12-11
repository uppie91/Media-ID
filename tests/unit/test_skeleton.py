"""Rooktests voor het projectskelet en de laagscheiding."""

from __future__ import annotations

import ast
import importlib
import socket
from pathlib import Path

import pytest

import media_tools
from media_tools.main import main

PAKKET = Path(media_tools.__file__).parent
LAGEN = ["domain", "application", "infrastructure", "ui"]


@pytest.mark.parametrize("laag", LAGEN)
def test_laag_is_importeerbaar(laag: str) -> None:
    importlib.import_module(f"media_tools.{laag}")


def _imports(pad: Path) -> set[str]:
    boom = ast.parse(pad.read_text(encoding="utf-8"))
    namen: set[str] = set()
    for knoop in ast.walk(boom):
        if isinstance(knoop, ast.Import):
            namen.update(a.name for a in knoop.names)
        elif isinstance(knoop, ast.ImportFrom) and knoop.module:
            namen.add(knoop.module)
    return namen


VERBODEN_IN_DOMEIN = ("PySide6", "requests", "http", "urllib", "socket", "media_tools.infrastructure", "media_tools.ui", "media_tools.application")


def test_domein_heeft_geen_io_of_ui_imports() -> None:
    for bestand in (PAKKET / "domain").rglob("*.py"):
        for naam in _imports(bestand):
            assert not naam.startswith(VERBODEN_IN_DOMEIN), f"{bestand.name} importeert {naam}"


def test_application_kent_geen_ui_of_infrastructuur() -> None:
    for bestand in (PAKKET / "application").rglob("*.py"):
        for naam in _imports(bestand):
            assert not naam.startswith(("PySide6", "media_tools.ui", "media_tools.infrastructure")), (
                f"{bestand.name} importeert {naam}"
            )


def test_nieuwe_code_importeert_oude_app_niet() -> None:
    for bestand in PAKKET.rglob("*.py"):
        for naam in _imports(bestand):
            assert "app_check_media" not in naam and not naam.startswith("metadata"), (
                f"{bestand.name} importeert oude code: {naam}"
            )


def test_entrypoint_versie(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert media_tools.__version__ in capsys.readouterr().out


def test_netwerk_is_geblokkeerd_in_tests() -> None:
    with pytest.raises(RuntimeError):
        socket.create_connection(("example.org", 443), timeout=1)
