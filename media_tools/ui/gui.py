"""Start de grafische app: ``media-id gui`` of ``media-id-gui``."""

from __future__ import annotations

import sys

from media_tools.application.services.library import library_sections
from media_tools.infrastructure.config.app_config import (
    ConfigError,
    default_config_path,
    load_app_config,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from media_tools.ui.start_window import StartWindow

    config_path = default_config_path()
    message = ""
    media: dict[str, tuple[str, ...]] = {}
    try:
        media = load_app_config(config_path).media
    except ConfigError as exc:
        message = f"config.json kan niet worden gebruikt: {exc}"
    else:
        if not config_path.exists():
            message = f"Geen config.json gevonden ({config_path}). Maak het aan met 'media-id config init' en vul de mediapaden in."

    app = QApplication.instance() or QApplication(sys.argv if argv is None else ["media-id", *argv])
    app.setApplicationName("Media-ID")
    window = StartWindow(library_sections(media), list_entries, message)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
