"""Lokale app-instellingen in ``config.json`` in de applicatiemap (naast ``secrets.json``).

Bevat geen sleutels, alleen instellingen zoals de mediapaden. Staat in ``.gitignore`` omdat
de paden per computer verschillen. Voorbeeld::

    {
      "media": {
        "films":  ["\\\\\\\\RASNAS\\\\Films-on-RasNas12"],
        "3d":     ["\\\\\\\\RASNAS\\\\3D-on-RasNas12"],
        "series": ["\\\\\\\\RASNAS\\\\TVShows-on-RasNas12"]
      }
    }

(In JSON moet elke backslash dubbel: ``\\\\RASNAS\\Films`` wordt ``"\\\\\\\\RASNAS\\\\Films"``.)
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from media_tools.infrastructure.config.credentials import application_dir

CONFIG_FILE_NAME = "config.json"
MEDIA_KINDS = ("films", "3d", "series")
TEMPLATE = {"media": {kind: [] for kind in MEDIA_KINDS}}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class AppConfig:
    media: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def paths(self, kind: str) -> tuple[str, ...]:
        return self.media.get(kind, ())


def default_config_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    override = env.get("MEDIA_ID_CONFIG_FILE")
    return Path(override) if override else application_dir() / CONFIG_FILE_NAME


def load_app_config(path: Path | None = None) -> AppConfig:
    path = default_config_path() if path is None else path
    if not path.exists():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        hint = " (let op: een backslash moet in JSON dubbel, \\\\)" if "escape" in exc.msg.lower() else ""
        raise ConfigError(f"{path} is geen geldige JSON (regel {exc.lineno}, kolom {exc.colno}){hint}") from None
    except OSError as exc:
        raise ConfigError(f"{path} kan niet worden gelezen: {exc.strerror}") from None
    media = raw.get("media") if isinstance(raw, dict) else None
    if media is None:
        return AppConfig()
    if not isinstance(media, dict):
        raise ConfigError(f"{path}: 'media' moet een object zijn met lijsten van paden")
    parsed: dict[str, tuple[str, ...]] = {}
    for kind, value in media.items():
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ConfigError(f"{path}: media.{kind} moet een pad of een lijst met paden zijn")
        parsed[str(kind)] = tuple(v for v in values if v.strip())
    return AppConfig(parsed)


def write_config_template(path: Path) -> bool:
    """Maak een leeg ``config.json`` aan. Overschrijft nooit; ``False`` als het al bestaat."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(TEMPLATE, handle, indent=2)
        handle.write("\n")
    return True
