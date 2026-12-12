"""Start de grafische app: ``media-id gui`` of ``media-id-gui``."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from media_tools.application.services.library import LibrarySection, library_sections
from media_tools.infrastructure.config.app_config import (
    ConfigError,
    default_config_path,
    load_app_config,
    write_config_template,
)
from media_tools.infrastructure.config.credentials import (
    default_secrets_path,
    write_template,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries


def load_sections(config_path: Path) -> tuple[list[LibrarySection], str]:
    """Bibliotheken uit config.json, plus een melding als het bestand ontbreekt of fout is."""
    try:
        media = load_app_config(config_path).media
    except ConfigError as exc:
        return library_sections({}), f"config.json kan niet worden gebruikt: {exc}"
    if not config_path.exists():
        return library_sections({}), "Geen config.json gevonden. Kies Instellingen > config.json bewerken… en vul de mediapaden in."
    return library_sections(media), ""


def open_in_editor(path: Path) -> None:
    """Open het bestand in Kladblok (Windows) of anders in de standaardeditor."""
    if sys.platform == "win32":
        subprocess.Popen(["notepad.exe", str(path)])  # vaste editor, pad uit eigen instellingen
        return
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise OSError(f"geen programma gevonden om {path.name} te openen")


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from media_tools.ui.main_window import EditableFile, MainWindow

    config_path = default_config_path()
    secrets_path = default_secrets_path()
    files = [
        EditableFile("config.json", config_path, write_config_template),
        EditableFile("secrets.json", secrets_path, write_template),
    ]
    app = QApplication.instance() or QApplication(sys.argv if argv is None else ["media-id", *argv])
    app.setApplicationName("Media-ID")
    window = MainWindow(lambda: load_sections(config_path), list_entries, files, open_in_editor)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
