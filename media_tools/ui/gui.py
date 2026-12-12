"""Start de grafische app: ``media-id gui`` of ``media-id-gui``."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

from media_tools.application.services.library import LibrarySection, library_sections
from media_tools.domain.folder_names import DEFAULT_SUBTITLE_EXTS, DEFAULT_VIDEO_EXTS
from media_tools.infrastructure.config.app_config import (
    ConfigError,
    default_config_path,
    load_app_config,
    write_config_template,
)
from media_tools.infrastructure.config.credentials import (
    CredentialsError,
    application_dir,
    default_secrets_path,
    load_credentials,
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


class IdentificationProvider:
    """Eén IdentificationService (met cache) voor de hele sessie; pas bij de eerste opvraging gemaakt.
    ``reset()`` na het opnieuw laden van de instellingen, zodat gewijzigde sleutels meetellen."""

    def __init__(self, secrets_path: Path, config_path: Path) -> None:
        self._secrets_path = secrets_path
        self._config_path = config_path
        self._service = None
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._service = None

    def get(self):
        from media_tools.app import build_query_service, make_cache
        from media_tools.application.services.identification_service import (
            IdentificationService,
        )

        with self._lock:
            if self._service is None:
                try:
                    credentials = load_credentials(self._secrets_path)
                except CredentialsError as exc:
                    raise RuntimeError(f"secrets.json: {exc}") from None
                try:
                    cache_settings = load_app_config(self._config_path).cache
                except ConfigError:
                    cache_settings = None
                self._queries = build_query_service(credentials, cache=make_cache(cache_settings))
                self._service = IdentificationService(self._queries)
            return self._service

    def queries(self):
        """De MetadataQueryService achter ``get()`` (zelfde cache)."""
        self.get()
        return self._queries


def media_exts(config_path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        config = load_app_config(config_path)
    except ConfigError:
        return DEFAULT_VIDEO_EXTS, DEFAULT_SUBTITLE_EXTS
    return config.video_exts, config.subtitle_exts


RENAME_LOG_NAME = "rename-log.jsonl"


def make_renamer(log_path: Path | None = None):
    from media_tools.application.services.rename import RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    return RenameService(LocalFileSystem(), JsonlRenameLog(log_path or application_dir() / RENAME_LOG_NAME))


def make_detail_services(provider: IdentificationProvider, config_path: Path, listdir=list_entries, renamer=None):
    from media_tools.application.services import folder_details as fd
    from media_tools.application.services.series_details import lookup_season
    from media_tools.ui.detail_panel import DetailServices

    return DetailServices(
        inspect=lambda sel: fd.inspect_folder(sel.kind, sel.name, sel.path, sel.depth, listdir, *media_exts(config_path)),
        lookup=lambda details: fd.lookup(provider.get(), details),
        choices=lambda proposal: fd.choice_list(provider.get(), proposal.identification),
        confirm=lambda proposal, candidate: fd.confirm(provider.get(), proposal.identification, candidate),
        lookup_season=lambda details: lookup_season(provider.queries(), details),
        prepare=renamer.prepare if renamer else None,
        apply=renamer.apply if renamer else None,
    )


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
    provider = IdentificationProvider(secrets_path, config_path)
    renamer = make_renamer()
    window = MainWindow(
        lambda: load_sections(config_path), list_entries, files, open_in_editor,
        make_detail_services(provider, config_path, renamer=renamer), provider.reset, renamer,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
