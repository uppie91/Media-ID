"""Echte bestandsoperaties voor hernoemen, en het logboek ``rename-log.jsonl``.

* Nooit overschrijven: bestaat het doel al, dan ``FileExistsError`` (ook op Linux/macOS, waar
  ``os.rename`` anders stil zou overschrijven).
* Alleen hoofdletters anders ('heat' -> 'Heat'): via een tijdelijke naam, want Windows en de
  NAS (SMB) zien dat als dezelfde naam.
* Lange paden op Windows via het ``\\\\?\\``-voorvoegsel (ook voor UNC-paden).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any


def extended(path: str) -> str:
    if sys.platform != "win32" or path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path.lstrip("\\")
    return "\\\\?\\" + os.path.abspath(path)


class LocalFileSystem:
    def exists(self, path: str) -> bool:
        return os.path.lexists(extended(path))

    def signature(self, path: str) -> tuple:
        st = os.stat(extended(path))
        is_dir = os.path.isdir(extended(path))
        return (is_dir, 0 if is_dir else st.st_size, 0 if is_dir else int(st.st_mtime))

    def _names_in(self, folder: str) -> set[str]:
        try:
            return set(os.listdir(extended(folder)))
        except OSError:
            return set()

    def rename(self, src: str, dst: str) -> None:
        src_x, dst_x = extended(src), extended(dst)
        case_only = src != dst and src.casefold() == dst.casefold()
        if case_only:
            # Op een hoofdletterongevoelig systeem 'bestaat' het doel al; check de exacte naam.
            if os.path.basename(dst) in self._names_in(os.path.dirname(dst)):
                raise FileExistsError(17, "doel bestaat al", dst)
            temp = f"{src_x}.__media-id-{uuid.uuid4().hex[:8]}"
            os.rename(src_x, temp)
            try:
                os.rename(temp, dst_x)
            except OSError:
                os.rename(temp, src_x)
                raise
            return
        if os.path.lexists(dst_x):
            raise FileExistsError(17, "doel bestaat al", dst)
        os.rename(src_x, dst_x)


class JsonlRenameLog:
    """Eén JSON-regel per actie. Bevat alleen paden, nooit sleutels."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def append(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                return []
            out = []
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return out
