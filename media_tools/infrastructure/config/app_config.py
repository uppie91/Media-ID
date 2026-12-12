"""Lokale app-instellingen in ``config.json`` in de applicatiemap (naast ``secrets.json``).

Bevat geen sleutels, alleen instellingen zoals de mediapaden. Staat in ``.gitignore`` omdat
de paden per computer verschillen. Voorbeeld::

    {
      "media": {
        "films":  ["\\\\\\\\RASNAS\\\\Films-on-RasNas12"],
        "3d":     ["\\\\\\\\RASNAS\\\\3D-on-RasNas12"],
        "series": ["\\\\\\\\RASNAS\\\\TVShows-on-RasNas12"]
      },
      "video_exts": ".mkv,.mp4,.m4v,.avi,...",
      "subtitle_exts": ".srt,.sub,.idx,.ass,.ssa",
      "cache": {"enabled": true, "ttl": 3600, "negative_ttl": 300, "max_entries": 2000}
    }

Ontbreken ``video_exts``/``subtitle_exts``/``cache``, dan gelden de standaardwaarden.
``cache``: geheugencache per opdracht; ``ttl`` en ``negative_ttl`` in seconden.
(In JSON moet elke backslash dubbel: ``\\\\RASNAS\\Films`` wordt ``"\\\\\\\\RASNAS\\\\Films"``.)
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from media_tools.domain.folder_names import DEFAULT_SUBTITLE_EXTS, DEFAULT_VIDEO_EXTS, parse_extensions
from media_tools.infrastructure.config.credentials import application_dir

CONFIG_FILE_NAME = "config.json"
MEDIA_KINDS = ("films", "3d", "series")
TEMPLATE = {
    "media": {kind: [] for kind in MEDIA_KINDS},
    "video_exts": ",".join(DEFAULT_VIDEO_EXTS),
    "subtitle_exts": ",".join(DEFAULT_SUBTITLE_EXTS),
}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class CacheSettings:
    enabled: bool = True
    ttl: int = 3600  # 'gevonden' blijft zo lang geldig (seconden)
    negative_ttl: int = 300  # 'niet gevonden' (seconden)
    max_entries: int = 2000


def _cache_settings(path: Path, raw: object) -> CacheSettings:
    if raw is None:
        return CacheSettings()
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: 'cache' moet een object zijn, bijv. {{\"enabled\": true, \"ttl\": 3600}}")
    values = {}
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"{path}: cache.enabled moet true of false zijn")
    values["enabled"] = enabled
    for key in ("ttl", "negative_ttl", "max_entries"):
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ConfigError(f"{path}: cache.{key} moet een geheel getal van 0 of meer zijn")
            values[key] = value
    return CacheSettings(**values)


@dataclass(frozen=True)
class AppConfig:
    media: dict[str, tuple[str, ...]] = field(default_factory=dict)
    video_exts: tuple[str, ...] = DEFAULT_VIDEO_EXTS        # bepalen welke mappen film-/seizoensmappen zijn
    subtitle_exts: tuple[str, ...] = DEFAULT_SUBTITLE_EXTS  # ondertitels: tellen niet als video
    cache: CacheSettings = field(default_factory=CacheSettings)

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
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: verwacht een JSON-object {{...}}")
    exts = {}
    for key, default in (("video_exts", DEFAULT_VIDEO_EXTS), ("subtitle_exts", DEFAULT_SUBTITLE_EXTS)):
        value = raw.get(key)
        if value is None:
            exts[key] = default
            continue
        if not isinstance(value, (str, list)) or (isinstance(value, list) and not all(isinstance(v, str) for v in value)):
            raise ConfigError(f'{path}: {key} moet een tekst zijn zoals ".mkv,.mp4" of een lijst')
        exts[key] = parse_extensions(value) or default
    overlap = set(exts["video_exts"]) & set(exts["subtitle_exts"])
    if overlap:
        raise ConfigError(f"{path}: {', '.join(sorted(overlap))} staat zowel in video_exts als in subtitle_exts; ondertitels horen alleen in subtitle_exts")
    exts["cache"] = _cache_settings(path, raw.get("cache"))
    media = raw.get("media")
    if media is None:
        return AppConfig(**exts)
    if not isinstance(media, dict):
        raise ConfigError(f"{path}: 'media' moet een object zijn met lijsten van paden")
    parsed: dict[str, tuple[str, ...]] = {}
    for kind, value in media.items():
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ConfigError(f"{path}: media.{kind} moet een pad of een lijst met paden zijn")
        parsed[str(kind)] = tuple(v for v in values if v.strip())
    return AppConfig(parsed, **exts)


def write_config_template(path: Path) -> bool:
    """Maak een leeg ``config.json`` aan. Overschrijft nooit; ``False`` als het al bestaat."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(TEMPLATE, handle, indent=2)
        handle.write("\n")
    return True
