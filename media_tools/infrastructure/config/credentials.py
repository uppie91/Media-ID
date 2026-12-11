"""Laden van API-sleutels uit een lokaal bestand buiten de repository.

Volgorde (eerste niet-lege waarde wint):
1. omgevingsvariabelen ``MEDIA_ID_*`` (handig voor tests en de commandline);
2. ``secrets.json`` in de app-datamap (Windows: ``%APPDATA%\\Media-ID``).

Sleutelwaarden worden nooit gelogd of in foutmeldingen opgenomen.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path

APP_DIR_NAME = "Media-ID"
SECRETS_FILE_NAME = "secrets.json"

# veld -> (sleutel in secrets.json, omgevingsvariabele)
_FIELDS: dict[str, tuple[str, str]] = {
    "tmdb_token": ("tmdb_token", "MEDIA_ID_TMDB_TOKEN"),
    "tmdb_api_key": ("tmdb_api_key", "MEDIA_ID_TMDB_API_KEY"),
    "omdb_api_key": ("omdb_api_key", "MEDIA_ID_OMDB_API_KEY"),
    "tvdb_api_key": ("tvdb_api_key", "MEDIA_ID_TVDB_API_KEY"),
    "tvdb_pin": ("tvdb_pin", "MEDIA_ID_TVDB_PIN"),
}

TEMPLATE: dict[str, str] = {json_key: "" for json_key, _ in _FIELDS.values()}


class CredentialsError(Exception):
    """Het sleutelbestand kon niet worden gelezen. De melding bevat nooit sleutelwaarden."""


@dataclass(frozen=True)
class Credentials:
    tmdb_token: str | None = None
    tmdb_api_key: str | None = None
    omdb_api_key: str | None = None
    tvdb_api_key: str | None = None
    tvdb_pin: str | None = None

    def __repr__(self) -> str:  # nooit waarden tonen
        parts = [f"{f.name}={'***' if getattr(self, f.name) else None}" for f in fields(self)]
        return f"Credentials({', '.join(parts)})"

    __str__ = __repr__

    def summary(self) -> dict[str, bool]:
        """Welke velden zijn ingevuld (zonder waarden)."""
        return {f.name: bool(getattr(self, f.name)) for f in fields(self)}


def default_app_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if sys.platform.startswith("win") or env.get("APPDATA"):
        base = env.get("APPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    base = env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / APP_DIR_NAME


def default_secrets_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    override = env.get("MEDIA_ID_SECRETS_FILE")
    return Path(override) if override else default_app_dir(env) / SECRETS_FILE_NAME


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_secrets_file(path: Path) -> dict[str, str | None]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise CredentialsError(f"{path} is geen geldige JSON (regel {exc.lineno}, kolom {exc.colno})") from None
    except OSError as exc:
        raise CredentialsError(f"{path} kan niet worden gelezen: {exc.strerror}") from None
    if not isinstance(raw, dict):
        raise CredentialsError(f"{path} moet een JSON-object zijn met sleutelnamen")
    known = {json_key for json_key, _ in _FIELDS.values()}
    return {k: _clean(v) for k, v in raw.items() if k in known}


def load_credentials(path: Path | None = None, env: Mapping[str, str] | None = None) -> Credentials:
    env = os.environ if env is None else env
    path = default_secrets_path(env) if path is None else path
    from_file = read_secrets_file(path)
    values: dict[str, str | None] = {}
    for attr, (json_key, env_key) in _FIELDS.items():
        values[attr] = _clean(env.get(env_key)) or from_file.get(json_key)
    return Credentials(**values)


def write_template(path: Path) -> bool:
    """Maak een leeg sleutelbestand aan. Overschrijft nooit; geeft ``False`` als het al bestaat."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(TEMPLATE, handle, indent=2)
        handle.write("\n")
    return True
