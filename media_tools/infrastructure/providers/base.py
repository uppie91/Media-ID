"""Gemeenschappelijke basis voor provideradapters.

Zorgt dat elke publieke methode een ``LookupResult`` teruggeeft en nooit een exception doorlaat.
"""

from __future__ import annotations

import functools
import json
import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from media_tools.domain.models import (
    CancelToken,
    LookupResult,
    LookupStatus,
    ProviderName,
)
from media_tools.infrastructure.http import (
    HttpClient,
    HttpRequest,
    HttpResponse,
    RequestCancelled,
    RetriesExhausted,
)

log = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., LookupResult])


class ProviderFailure(Exception):
    """Interne fout die door ``guarded`` naar een ``LookupResult`` wordt vertaald."""

    def __init__(self, status: LookupStatus, message: str, attempts: int = 0):
        super().__init__(message)
        self.status = status
        self.message = message
        self.attempts = attempts


class _AttemptCounter:
    def __init__(self) -> None:
        self.count = 0  # HTTP-verzoeken
        self.retries = 0  # herhalingen na tijdelijke fouten


def guarded(method: F) -> F:
    """Vertaal elke fout in een expliciete status; geen fout wordt als succes gepresenteerd."""

    @functools.wraps(method)
    def wrapper(self: "BaseProvider", *args: Any, **kwargs: Any) -> LookupResult:
        cancel: CancelToken | None = kwargs.get("cancel")
        if not self.configured:
            return LookupResult(self.name, LookupStatus.NOT_CONFIGURED, message=f"Geen sleutel ingesteld voor {self.name.value}")
        if cancel is not None and cancel.cancelled:
            return LookupResult(self.name, LookupStatus.CANCELLED, message="Geannuleerd")
        counter = _AttemptCounter()
        self._local.counter = counter
        try:
            result = method(self, *args, **kwargs)
        except ProviderFailure as exc:
            return LookupResult(self.name, exc.status, message=exc.message, attempts=counter.count, retries=counter.retries)
        except RequestCancelled:
            return LookupResult(self.name, LookupStatus.CANCELLED, message="Geannuleerd", attempts=counter.count, retries=counter.retries)
        except (KeyError, TypeError, ValueError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            log.warning("%s: onverwacht antwoord in %s: %s", self.name.value, method.__name__, type(exc).__name__)
            return LookupResult(
                self.name,
                LookupStatus.INVALID_RESPONSE,
                message=f"Onverwacht antwoord van {self.name.value} ({type(exc).__name__})",
                attempts=counter.count,
                retries=counter.retries,
            )
        finally:
            self._local.counter = None
        if result.attempts == 0 and counter.count:
            result = LookupResult(result.provider, result.status, result.value, result.message, counter.count, counter.retries)
        return result

    return wrapper  # type: ignore[return-value]


class BaseProvider:
    name: ProviderName

    def __init__(self, http: HttpClient):
        self._http = http
        self._local = threading.local()  # pogingenteller per thread

    @property
    def configured(self) -> bool:  # pragma: no cover - wordt overschreven
        raise NotImplementedError

    def _found(self, value: Any, message: str = "") -> LookupResult:
        return LookupResult(self.name, LookupStatus.FOUND, value=value, message=message)

    def _status(self, status: LookupStatus, message: str) -> LookupResult:
        return LookupResult(self.name, status, message=message)

    def _send(self, request: HttpRequest, cancel: CancelToken | None) -> HttpResponse:
        try:
            response, attempts = self._http.send(request, cancel)
        except RetriesExhausted as exc:
            self._count(exc.attempts)
            if exc.last_status == 429:
                raise ProviderFailure(LookupStatus.RATE_LIMITED, f"{self.name.value}: limiet bereikt, probeer het later opnieuw") from None
            raise ProviderFailure(LookupStatus.UNAVAILABLE, str(exc)) from None
        self._count(attempts)
        return response

    def _count(self, attempts: int) -> None:
        counter = getattr(self._local, "counter", None)
        if counter is not None:
            counter.count += attempts
            counter.retries += max(0, attempts - 1)

    def _get_json(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        cancel: CancelToken | None = None,
        not_found_message: str = "Niet gevonden",
    ) -> Any:
        response = self._send(HttpRequest("GET", url, params or {}, headers or {}), cancel)
        return self._interpret(response, not_found_message)

    def _interpret(self, response: HttpResponse, not_found_message: str) -> Any:
        if response.status in (401, 403):
            raise ProviderFailure(LookupStatus.AUTH_FAILED, f"{self.name.value}: sleutel geweigerd (HTTP {response.status})")
        if response.status == 404:
            raise ProviderFailure(LookupStatus.NOT_FOUND, not_found_message)
        if response.status == 429:
            raise ProviderFailure(LookupStatus.RATE_LIMITED, f"{self.name.value}: limiet bereikt")
        if response.status >= 400:
            raise ProviderFailure(LookupStatus.UNAVAILABLE, f"{self.name.value}: HTTP {response.status}")
        return response.json()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ProviderFailure(LookupStatus.INVALID_INPUT, message)


def as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).replace(",", "").strip())
    except ValueError:
        return None


def as_float(value: Any) -> float | None:
    if value is None or value in ("", "N/A"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if not text or text == "N/A" else text
