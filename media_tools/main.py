"""Enige productie-entrypoint van Media-ID (UI volgt in een latere stap)."""

from __future__ import annotations

import sys

from media_tools import __version__


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(f"Media-ID {__version__}")
        return 0
    print("Media-ID: de gebruikersinterface is nog niet gebouwd.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
