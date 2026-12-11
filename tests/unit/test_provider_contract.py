"""Contracttests die voor élke provider gelden (spec stap 1.5)."""

from __future__ import annotations

import pytest

from media_tools.application.ports.metadata_provider import MetadataProvider
from media_tools.domain.models import CancelToken, LookupResult, LookupStatus, MediaKind, ProviderIds, SeasonOrder
from media_tools.infrastructure.providers.omdb import OMDbProvider
from media_tools.infrastructure.providers.tmdb import TMDbProvider
from media_tools.infrastructure.providers.tvdb import TVDBProvider
from media_tools.infrastructure.providers.tvmaze import TVMazeProvider
from tests.fakes import FakeTransport, fixture, make_http, network_down, resp

IDS = ProviderIds(imdb="tt0903747", tmdb=1396, tvdb=81189)


def build(kind: str, transport: FakeTransport, configured: bool = True):
    http = make_http(transport, kind)
    if kind == "tmdb":
        return TMDbProvider(http, token="tok" if configured else None)
    if kind == "omdb":
        return OMDbProvider(http, api_key="key" if configured else None)
    if kind == "tvmaze":
        return TVMazeProvider(http)  # geen sleutel nodig
    if configured:  # TVDB logt eerst in
        transport.routes.setdefault(("POST", "/v4/login"), resp(200, fixture("tvdb/login.json")))
    return TVDBProvider(http, api_key="key" if configured else None)


CALLS = {
    "check": lambda p, c=None: p.check(cancel=c),
    "search_movie": lambda p, c=None: p.search(MediaKind.MOVIE, "Titel", 1999, cancel=c),
    "search_series": lambda p, c=None: p.search(MediaKind.SERIES, "Titel", cancel=c),
    "movie": lambda p, c=None: p.get_movie(ProviderIds(imdb="tt0133093", tmdb=603), cancel=c),
    "series": lambda p, c=None: p.get_series(IDS, cancel=c),
    "seasons": lambda p, c=None: p.get_seasons(IDS, SeasonOrder.OFFICIAL, cancel=c),
    "episodes": lambda p, c=None: p.get_episodes(IDS, 1, SeasonOrder.OFFICIAL, cancel=c),
}

PROVIDERS = ["tmdb", "omdb", "tvdb", "tvmaze"]
KEYED = ["tmdb", "omdb", "tvdb"]


@pytest.mark.parametrize("kind", PROVIDERS)
def test_voldoet_aan_protocol(kind):
    assert isinstance(build(kind, FakeTransport()), MetadataProvider)


@pytest.mark.parametrize("kind", KEYED)
@pytest.mark.parametrize("call", CALLS)
def test_zonder_sleutel_geen_netwerk(kind, call):
    transport = FakeTransport()
    result = CALLS[call](build(kind, transport, configured=False))
    assert result.status is LookupStatus.NOT_CONFIGURED
    assert transport.requests == []


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_server_fout_wordt_unavailable(kind, call):
    transport = FakeTransport(default=resp(503))
    if kind == "tvdb":
        transport.add("POST", "/v4/login", resp(503))
    result = CALLS[call](build(kind, transport))
    assert isinstance(result, LookupResult)
    assert result.status in (LookupStatus.UNAVAILABLE, LookupStatus.UNSUPPORTED)
    if result.status is LookupStatus.UNAVAILABLE:
        assert result.attempts == 3


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_netwerk_weg_wordt_unavailable(kind, call):
    transport = FakeTransport(default=network_down)
    if kind == "tvdb":
        transport.add("POST", "/v4/login", network_down)
    result = CALLS[call](build(kind, transport))
    assert result.status in (LookupStatus.UNAVAILABLE, LookupStatus.UNSUPPORTED)


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_kapotte_json_wordt_invalid_response(kind, call):
    broken = resp(200, raw=b"<html>geen json</html>")
    transport = FakeTransport(default=broken)
    if kind == "tvdb" and call == "check":
        transport.add("POST", "/v4/login", broken)
    result = CALLS[call](build(kind, transport))
    assert result.status in (LookupStatus.INVALID_RESPONSE, LookupStatus.UNSUPPORTED)


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_onverwachte_structuur_wordt_invalid_response(kind, call):
    odd = resp(200, ["onverwacht", 1])
    transport = FakeTransport(default=odd)
    if kind == "tvdb" and call == "check":
        transport.add("POST", "/v4/login", odd)
    result = CALLS[call](build(kind, transport))
    assert result.status in (LookupStatus.INVALID_RESPONSE, LookupStatus.UNSUPPORTED)


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_geweigerde_sleutel_wordt_auth_failed(kind, call):
    transport = FakeTransport(default=resp(401, fixture("omdb/invalid_key.json") if kind == "omdb" else {"status_message": "Invalid"}))
    if kind == "tvdb":
        transport.add("POST", "/v4/login", resp(401, {"status": "failure"}))
    result = CALLS[call](build(kind, transport))
    assert result.status in (LookupStatus.AUTH_FAILED, LookupStatus.UNSUPPORTED)


@pytest.mark.parametrize("kind", PROVIDERS)
@pytest.mark.parametrize("call", CALLS)
def test_vooraf_geannuleerd_geen_netwerk(kind, call):
    transport = FakeTransport()
    token = CancelToken()
    token.cancel()
    result = CALLS[call](build(kind, transport), token)
    assert result.status is LookupStatus.CANCELLED
    assert transport.requests == []


@pytest.mark.parametrize("kind", PROVIDERS)
def test_lege_titel_is_ongeldige_invoer(kind):
    transport = FakeTransport()
    result = build(kind, transport).search(MediaKind.SERIES, "   ")
    assert result.status is LookupStatus.INVALID_INPUT
    assert [r for r in transport.requests if "login" not in r.url] == []
