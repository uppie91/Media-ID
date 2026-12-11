"""Nep-transportlaag voor offline providertests."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from media_tools.domain.models import CancelToken
from media_tools.infrastructure.http import HttpClient, HttpRequest, HttpResponse, RetryPolicy, TransportError

FIXTURES = Path(__file__).parent / "fixtures" / "providers"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def resp(status: int = 200, body: Any = None, headers: dict[str, str] | None = None, raw: bytes | None = None) -> HttpResponse:
    data = raw if raw is not None else json.dumps(body if body is not None else {}).encode("utf-8")
    return HttpResponse(status, data, headers or {})


Reply = HttpResponse | Exception | Callable[[HttpRequest], HttpResponse]


@dataclass
class FakeTransport:
    """Beantwoordt requests op basis van (methode, pad). Een lijst antwoorden wordt in volgorde afgespeeld."""

    routes: dict[tuple[str, str], Reply | list[Reply]] = field(default_factory=dict)
    default: Reply | None = None
    requests: list[HttpRequest] = field(default_factory=list)

    def add(self, method: str, path: str, *replies: Reply) -> "FakeTransport":
        self.routes[(method, path)] = list(replies) if len(replies) > 1 else replies[0]
        return self

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        key = (request.method, urlsplit(request.url).path)
        reply = self.routes.get(key, self.default)
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if reply is None:
            return resp(404, {"error": f"geen route voor {key}"})
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(request)
        return reply


def no_sleep(seconds: float, cancel: CancelToken | None) -> bool:
    return bool(cancel and cancel.cancelled)


def make_http(transport: FakeTransport, name: str = "test", attempts: int = 3) -> HttpClient:
    return HttpClient(name, transport, min_interval=0.0, policy=RetryPolicy(max_attempts=attempts), sleeper=no_sleep)


def network_down(request: HttpRequest) -> HttpResponse:
    raise TransportError("ConnectionError")


def fast_service(credentials, transport: FakeTransport):
    """Querieservice zonder echte wachttijden (rate limit/backoff) voor tests."""
    from media_tools.app import build_query_service

    return build_query_service(credentials, transport, http_factory=lambda name, t: make_http(t, name))
