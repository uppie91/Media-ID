from __future__ import annotations

from media_tools.domain.models import LookupStatus, MediaKind, ProviderIds, SeasonOrder
from media_tools.infrastructure.providers.tvdb import TVDBProvider
from tests.fakes import FakeTransport, fixture, make_http, resp

LOGIN = ("POST", "/v4/login")


def provider(t, pin=None):
    t.routes.setdefault(LOGIN, resp(200, fixture("tvdb/login.json")))
    return TVDBProvider(make_http(t, "tvdb"), api_key="KEY-GEHEIM", pin=pin)


def ext():
    return resp(200, fixture("tvdb/series_extended.json"))


def test_login_een_keer_en_token_hergebruikt():
    t = FakeTransport().add("GET", "/v4/series/81189/extended", ext())
    p = provider(t, pin="1234")
    p.get_series(ProviderIds(tvdb=81189))
    p.get_series(ProviderIds(tvdb=81189))
    logins = [r for r in t.requests if r.url.endswith("/login")]
    assert len(logins) == 1
    assert logins[0].json_body == {"apikey": "KEY-GEHEIM", "pin": "1234"}
    assert t.requests[-1].headers["Authorization"] == "Bearer FAKE-TOKEN-1"


def test_verlopen_token_een_keer_opnieuw_inloggen():
    t = FakeTransport().add("GET", "/v4/series/81189/extended", resp(401), ext())
    t.add(*LOGIN, resp(200, {"data": {"token": "T1"}}), resp(200, {"data": {"token": "T2"}}))
    result = provider(t).get_series(ProviderIds(tvdb=81189))
    assert result.ok
    assert t.requests[-1].headers["Authorization"] == "Bearer T2"


def test_blijvend_401_wordt_auth_failed():
    t = FakeTransport().add("GET", "/v4/series/81189/extended", resp(401))
    assert provider(t).get_series(ProviderIds(tvdb=81189)).status is LookupStatus.AUTH_FAILED


def test_login_geweigerd():
    t = FakeTransport().add(*LOGIN, resp(401, {"status": "failure"}))
    result = provider(t).check()
    assert result.status is LookupStatus.AUTH_FAILED and "KEY-GEHEIM" not in result.message


def test_zoeken_series_met_imdb_uit_remote_ids():
    t = FakeTransport().add("GET", "/v4/search", resp(200, fixture("tvdb/search_series.json")))
    result = provider(t).search(MediaKind.SERIES, "Breaking Bad", 2008)
    assert len(result.value) == 1  # kapot resultaat zonder ID wordt overgeslagen
    c = result.value[0]
    assert (c.title, c.year, c.ids.tvdb, c.ids.imdb) == ("Breaking Bad", 2008, 81189, "tt0903747")
    assert t.requests[-1].params == {"query": "Breaking Bad", "type": "series", "year": 2008}


def test_films_niet_via_tvdb():
    t = FakeTransport()
    p = provider(t)
    assert p.search(MediaKind.MOVIE, "x").status is LookupStatus.UNSUPPORTED
    assert p.get_movie(ProviderIds(imdb="tt0133093")).status is LookupStatus.UNSUPPORTED
    assert t.requests == []


def test_serie_via_imdb_remoteid():
    t = (FakeTransport()
         .add("GET", "/v4/search/remoteid/tt0903747", resp(200, fixture("tvdb/remoteid.json")))
         .add("GET", "/v4/series/81189/extended", ext()))
    series = provider(t).get_series(ProviderIds(imdb="tt0903747")).value
    assert (series.title, series.year, series.ids.tvdb, series.ids.imdb) == ("Breaking Bad", 2008, 81189, "tt0903747")
    assert series.season_count == 2  # officiële seizoenen 1 en 2; specials (0) tellen niet mee


def test_onbekend_imdb_is_not_found():
    t = FakeTransport().add("GET", "/v4/search/remoteid/tt9999999", resp(200, fixture("tvdb/remoteid_empty.json")))
    assert provider(t).get_series(ProviderIds(imdb="tt9999999")).status is LookupStatus.NOT_FOUND


def test_onbekende_serie_404():
    t = FakeTransport().add("GET", "/v4/series/1/extended", resp(404, fixture("tvdb/not_found.json")))
    assert provider(t).get_series(ProviderIds(tvdb=1)).status is LookupStatus.NOT_FOUND


def test_seizoenen_per_volgorde():
    t = FakeTransport().add("GET", "/v4/series/81189/extended", ext())
    p = provider(t)
    official = p.get_seasons(ProviderIds(tvdb=81189), SeasonOrder.OFFICIAL)
    assert [(s.number, s.provider_season_id) for s in official.value] == [(0, 30272), (1, 30273), (2, 30274)]
    assert official.message == ""
    absolute = p.get_seasons(ProviderIds(tvdb=81189), SeasonOrder.ABSOLUTE)
    assert [(s.number, s.order) for s in absolute.value] == [(1, SeasonOrder.ABSOLUTE)]


def test_dubbel_seizoennummer_wordt_gemeld():
    t = FakeTransport().add("GET", "/v4/series/81189/extended", ext())
    result = provider(t).get_seasons(ProviderIds(tvdb=81189), SeasonOrder.DVD)
    assert result.ok and len(result.value) == 2
    assert "[1]" in result.message


def test_afleveringen_over_meerdere_paginas_en_filter_op_seizoen():
    t = FakeTransport().add(
        "GET", "/v4/series/81189/episodes/official",
        resp(200, fixture("tvdb/episodes_s1_page0.json")), resp(200, fixture("tvdb/episodes_s1_page1.json")),
    )
    eps = provider(t).get_episodes(ProviderIds(tvdb=81189), 1).value
    assert [(e.season, e.number, e.title) for e in eps] == [(1, 1, "Pilot"), (1, 2, "Cat's in the Bag...")]
    pages = [r.params["page"] for r in t.requests if "episodes" in r.url]
    assert pages == [0, 1]


def test_afleveringen_dvd_volgorde_gebruikt_juiste_endpoint():
    t = FakeTransport().add("GET", "/v4/series/81189/episodes/dvd", resp(200, fixture("tvdb/episodes_s1_page1.json")))
    result = provider(t).get_episodes(ProviderIds(tvdb=81189), 1, SeasonOrder.DVD)
    assert result.ok and t.requests[-1].params["season"] == 1


def test_geen_afleveringen_is_not_found():
    t = FakeTransport().add("GET", "/v4/series/81189/episodes/official", resp(200, {"data": {"episodes": []}, "links": {"next": None}}))
    assert provider(t).get_episodes(ProviderIds(tvdb=81189), 9).status is LookupStatus.NOT_FOUND
