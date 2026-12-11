from __future__ import annotations

import logging

import pytest

from media_tools.domain.models import CancelToken
from media_tools.infrastructure.http import (
    HttpClient,
    HttpRequest,
    RateLimiter,
    RequestCancelled,
    RetriesExhausted,
    RetryPolicy,
    TransportError,
    safe_url,
)
from tests.fakes import FakeTransport, resp

URL = "https://api.example.test/pad"


class SleepRecorder:
    def __init__(self, cancel_after: int | None = None):
        self.calls: list[float] = []
        self.cancel_after = cancel_after

    def __call__(self, seconds: float, cancel: CancelToken | None) -> bool:
        self.calls.append(seconds)
        if self.cancel_after is not None and len(self.calls) >= self.cancel_after and cancel:
            cancel.cancel()
        return bool(cancel and cancel.cancelled)


def client(transport, sleeper=None, attempts=4):
    return HttpClient("test", transport, min_interval=0.0, policy=RetryPolicy(max_attempts=attempts), sleeper=sleeper or SleepRecorder())


def test_retry_bij_503_daarna_succes():
    t = FakeTransport().add("GET", "/pad", resp(503), resp(503), resp(200, {"ok": True}))
    response, attempts = client(t).send(HttpRequest("GET", URL))
    assert response.status == 200 and attempts == 3


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_geen_retry_bij_permanente_fout(status):
    t = FakeTransport().add("GET", "/pad", resp(status))
    response, attempts = client(t).send(HttpRequest("GET", URL))
    assert response.status == status and attempts == 1 and len(t.requests) == 1


def test_retry_after_wordt_gerespecteerd():
    sleeper = SleepRecorder()
    t = FakeTransport().add("GET", "/pad", resp(429, headers={"retry-after": "7"}), resp(200))
    client(t, sleeper).send(HttpRequest("GET", URL))
    assert 7.0 in sleeper.calls


def test_retry_after_heeft_bovengrens():
    sleeper = SleepRecorder()
    t = FakeTransport().add("GET", "/pad", resp(429, headers={"Retry-After": "9999"}), resp(200))
    client(t, sleeper).send(HttpRequest("GET", URL))
    assert max(sleeper.calls) == RetryPolicy().retry_after_max


def test_aanhoudende_429_geeft_retries_exhausted():
    t = FakeTransport(default=resp(429))
    with pytest.raises(RetriesExhausted) as exc:
        client(t, attempts=3).send(HttpRequest("GET", URL))
    assert exc.value.last_status == 429 and exc.value.attempts == 3 and len(t.requests) == 3


def test_netwerkfout_wordt_herhaald():
    t = FakeTransport().add("GET", "/pad", TransportError("ConnectTimeout"), resp(200))
    response, attempts = client(t).send(HttpRequest("GET", URL))
    assert response.status == 200 and attempts == 2


def test_backoff_groeit_exponentieel():
    sleeper = SleepRecorder()
    t = FakeTransport(default=resp(500))
    with pytest.raises(RetriesExhausted):
        client(t, sleeper, attempts=4).send(HttpRequest("GET", URL))
    assert len(sleeper.calls) == 3
    assert sleeper.calls[0] <= 0.8 and sleeper.calls[2] >= 1.6


def test_annuleren_tijdens_wachten():
    token = CancelToken()
    t = FakeTransport(default=resp(503))
    with pytest.raises(RequestCancelled):
        client(t, SleepRecorder(cancel_after=1)).send(HttpRequest("GET", URL), token)
    assert len(t.requests) == 1


def test_rate_limiter_houdt_interval_aan():
    now = [100.0]
    limiter = RateLimiter(0.5, clock=lambda: now[0])
    assert limiter.reserve() == 0.0
    assert limiter.reserve() == pytest.approx(0.5)
    assert limiter.reserve() == pytest.approx(1.0)
    now[0] = 102.0
    assert limiter.reserve() == 0.0


def test_logregels_bevatten_geen_querystring(caplog):
    caplog.set_level(logging.INFO)
    t = FakeTransport().add("GET", "/pad", resp(200))
    client(t).send(HttpRequest("GET", URL + "?apikey=GEHEIM", params={"apikey": "GEHEIM"}, headers={"Authorization": "Bearer GEHEIM"}))
    assert "GEHEIM" not in caplog.text
    assert "/pad" in caplog.text


def test_safe_url():
    assert safe_url("https://x.test/a/b?apikey=1#f") == "https://x.test/a/b"
