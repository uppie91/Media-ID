"""Enige productie-entrypoint van Media-ID.

Zolang de UI nog niet bestaat, start dit de commandline-tool.
"""

from __future__ import annotations

from media_tools.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
