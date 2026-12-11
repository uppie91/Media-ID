"""Gedeelde testinstellingen: alles draait offline."""

from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True)
def _geen_netwerk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blokkeer netwerkverbindingen, zodat geen test per ongeluk een echte API aanroept."""

    def _blokkeer(*args, **kwargs):
        raise RuntimeError("Netwerktoegang is in tests niet toegestaan")

    monkeypatch.setattr(socket.socket, "connect", _blokkeer)
    monkeypatch.setattr(socket, "create_connection", _blokkeer)
