"""Gedeelde HTTP-laag voor alle providers.

- begrensde timeouts;
- retry alleen bij netwerkfouten, 429 en 5xx, met exponential backoff + jitter;
- ``Retry-After`` wordt gerespecteerd (met een bovengrens);
- een rate limiter per provider, ook bij gelijktijdig gebruik;
- annuleren onderbreekt ook een lopende wachttijd;
- logregels bevatten nooit querystrings of headers (daar kunnen sleutels in staan).
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from media_tools.domain.models import CancelToken

log = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    params: Mapping[str, Any] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    json_body: Any = None
    timeout: float = 15.0


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        for key, value in self.headers.items():
            if key.lower() == wanted:
                return value
        return None


class TransportError(Exception):
    """Netwerkfout zonder HTTP-antwoord (DNS, verbinding, timeout)."""


class RequestCancelled(Exception):
    pass


class RetriesExhausted(Exception):
    """Ook na alle pogingen geen bruikbaar antwoord."""

    def __init__(self, message: str, last_status: int | None, attempts: int):
        super().__init__(message)
        self.last_status = last_status
        self.attempts = attempts


Transport = Callable[[HttpRequest], HttpResponse]


class RequestsTransport:
    """Echte transportlaag op basis van ``requests``."""

    def __init__(self, user_agent: str = "Media-ID/0.1"):
        import requests  # lokaal: tests hebben deze transportlaag niet nodig

        self._requests = requests
        self._session = requests.Session()
        self._session.headers["User-Agent"] = user_agent
        self._lock = threading.Lock()

    def __call__(self, request: HttpRequest) -> HttpResponse:
        try:
            with self._lock:
                resp = self._session.request(
                    request.method,
                    request.url,
                    params=dict(request.params) or None,
                    headers=dict(request.headers),
                    json=request.json_body,
                    timeout=request.timeout,
                )
        except self._requests.RequestException as exc:
            raise TransportError(type(exc).__name__) from None
        return HttpResponse(resp.status_code, resp.content, dict(resp.headers))


class RateLimiter:
    """Minimaal interval tussen requests, gedeeld door alle threads van één provider."""

    def __init__(self, min_interval: float, clock: Callable[[], float] = time.monotonic):
        self._min_interval = min_interval
        self._clock = clock
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def reserve(self) -> float:
        """Reserveer een slot en geef terug hoe lang de aanroeper moet wachten."""
        with self._lock:
            now = self._clock()
            start = max(now, self._next_allowed)
            self._next_allowed = start + self._min_interval
            return start - now


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4  # 1 poging + 3 retries
    backoff_base: float = 0.8
    backoff_max: float = 8.0
    retry_after_max: float = 30.0


def safe_url(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


class HttpClient:
    def __init__(
        self,
        name: str,
        transport: Transport,
        *,
        min_interval: float = 0.25,
        policy: RetryPolicy | None = None,
        sleeper: Callable[[float, CancelToken | None], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ):
        self.name = name
        self._transport = transport
        self._limiter = RateLimiter(min_interval, clock)
        self._policy = policy or RetryPolicy()
        self._sleep = sleeper or _default_sleep
        self._rng = rng or random.Random()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), self._policy.retry_after_max)
            except ValueError:
                pass
        base = min(self._policy.backoff_base * (2 ** (attempt - 1)), self._policy.backoff_max)
        return base * (0.5 + self._rng.random() / 2)

    def _wait(self, seconds: float, cancel: CancelToken | None) -> None:
        if seconds > 0 and self._sleep(seconds, cancel):
            raise RequestCancelled()
        if cancel is not None and cancel.cancelled:
            raise RequestCancelled()

    def send(self, request: HttpRequest, cancel: CancelToken | None = None) -> tuple[HttpResponse, int]:
        """Verstuur met retries. Geeft (antwoord, aantal pogingen) terug.

        Een antwoord met een niet-herhaalbare status (bijv. 401 of 404) wordt direct teruggegeven;
        de provider bepaalt wat die status betekent.
        """
        last_status: int | None = None
        last_error = ""
        for attempt in range(1, self._policy.max_attempts + 1):
            self._wait(self._limiter.reserve(), cancel)
            started = time.monotonic()
            try:
                response = self._transport(request)
            except TransportError as exc:
                last_status, last_error = None, str(exc)
                log.warning("%s %s %s: netwerkfout %s (poging %d)", self.name, request.method, safe_url(request.url), exc, attempt)
            else:
                log.info(
                    "%s %s %s -> %d (%.0f ms, poging %d)",
                    self.name, request.method, safe_url(request.url), response.status,
                    (time.monotonic() - started) * 1000, attempt,
                )
                if response.status not in RETRY_STATUSES:
                    return response, attempt
                last_status, last_error = response.status, f"HTTP {response.status}"
                if attempt < self._policy.max_attempts:
                    self._wait(self._backoff(attempt, response.header("Retry-After")), cancel)
                continue
            if attempt < self._policy.max_attempts:
                self._wait(self._backoff(attempt, None), cancel)
        raise RetriesExhausted(
            f"{self.name}: geen antwoord na {self._policy.max_attempts} pogingen ({last_error})",
            last_status,
            self._policy.max_attempts,
        )


def _default_sleep(seconds: float, cancel: CancelToken | None) -> bool:
    if cancel is not None:
        return cancel.wait(seconds)
    time.sleep(seconds)
    return False
