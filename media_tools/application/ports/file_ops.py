"""Contracten voor hernoemen: het bestandssysteem en het logboek.

De hernoemlogica (``services/rename.py``) kent alleen deze contracten; de echte implementatie
staat in ``infrastructure/filesystem/renamer.py``. Tests gebruiken een tijdelijke map of een nep.
"""

from __future__ import annotations

from typing import Any, Protocol


class RenameFileSystem(Protocol):
    def exists(self, path: str) -> bool: ...

    def signature(self, path: str) -> tuple:
        """Iets dat verandert als het bestand of de map verandert (bijv. grootte en wijzigtijd)."""
        ...

    def rename(self, src: str, dst: str) -> None:
        """Hernoem; mag nooit een bestaand doel overschrijven. Geeft OSError bij een fout."""
        ...


class RenameLog(Protocol):
    def append(self, entry: dict[str, Any]) -> None: ...

    def entries(self) -> list[dict[str, Any]]: ...
