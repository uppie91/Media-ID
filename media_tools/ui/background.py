"""Werk buiten de UI-thread uitvoeren (bijv. een map lezen op een trage netwerkschijf).

``run_in_background(fn, on_done, on_error)`` voert ``fn()`` uit in de globale threadpool en
roept ``on_done(resultaat)`` of ``on_error(exc)`` daarna aan op de UI-thread.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

_active: set[_Relay] = set()


class _Relay(QObject):
    """Leeft op de UI-thread; signalen vanuit de worker komen daardoor via de event-loop binnen."""

    done = Signal(object)
    failed = Signal(object)

    def __init__(self, on_done: Callable[[Any], None], on_error: Callable[[Exception], None] | None) -> None:
        super().__init__()
        self._on_done = on_done
        self._on_error = on_error
        self.done.connect(self._handle_done)
        self.failed.connect(self._handle_failed)

    @Slot(object)
    def _handle_done(self, result: object) -> None:
        _active.discard(self)
        self._on_done(result)

    @Slot(object)
    def _handle_failed(self, exc: object) -> None:
        _active.discard(self)
        if self._on_error is not None:
            self._on_error(exc)  # type: ignore[arg-type]


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], relay: _Relay) -> None:
        super().__init__()
        self._fn = fn
        self._relay = relay

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - wordt als fout aan de UI doorgegeven
            self._relay.failed.emit(exc)
        else:
            self._relay.done.emit(result)


def run_in_background(
    fn: Callable[[], Any],
    on_done: Callable[[Any], None],
    on_error: Callable[[Exception], None] | None = None,
) -> None:
    relay = _Relay(on_done, on_error)
    _active.add(relay)
    QThreadPool.globalInstance().start(_Task(fn, relay))
