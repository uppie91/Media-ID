"""Enige productie-entrypoint van Media-ID.

Start de commandline-tool; de grafische app start met ``media-id gui`` of ``media-id-gui``.
"""

from __future__ import annotations

from media_tools.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
