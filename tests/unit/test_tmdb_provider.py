from __future__ import annotations

import logging

from media_tools.domain.models import LookupStatus, MediaKind, ProviderIds, SeasonOrder
from media_tools.infrastructure.providers.tmdb import TMDbProvider
from tests.fakes import FakeTransport, fixture, make_http, resp


def provider(t, **kw):
    kw = kw or {"token": "TOKEN-GEHEIM"}
    return TMDbProvider(make_http(t, "tmdb"), **kw)


def test_zoek_film_met_jaar():
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_movie.json")))
    result = provider(t).search(MediaKind.MOVIE, " The Matrix ", 1999)
    assert result.ok
    first = result.value[0]
    assert (first.title, first.year, first.ids.tmdb) == ("The Matrix", 1999, 603)
    assert result.value[1].year is None
    assert t.requests[0].params["query"] == "The Matrix"
    assert t.requests[0].params["year"] == 1999


def test_zoek_serie_gebruikt_first_air_date_year():
    t = FakeTransport().add("GET", "/3/search/tv", resp(200, fixture("tmdb/search_tv.json")))
    result = provider(t).search(MediaKind.SERIES, "Breaking Bad", 2008)
    assert result.ok and result.value[0].year == 2008
    assert t.requests[0].params["first_air_date_year"] == 2008


def test_geen_resultaten_is_not_found():
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_empty.json")))
    assert provider(t).search(MediaKind.MOVIE, "Bestaat niet").status is LookupStatus.NOT_FOUND


def test_bearer_token_in_header_niet_in_params():
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_movie.json")))
    provider(t).search(MediaKind.MOVIE, "x")
    assert t.requests[0].headers["Authorization"] == "Bearer TOKEN-GEHEIM"
    assert "api_key" not in t.requests[0].params


def test_api_key_als_parameter_zonder_token():
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_movie.json")))
    provider(t, api_key="KEY").search(MediaKind.MOVIE, "x")
    assert t.requests[0].params["api_key"] == "KEY"
    assert "Authorization" not in t.requests[0].headers


def test_film_via_imdb_id_gebruikt_find():
    t = (FakeTransport()
         .add("GET", "/3/find/tt0133093", resp(200, fixture("tmdb/find_movie.json")))
         .add("GET", "/3/movie/603", resp(200, fixture("tmdb/movie.json"))))
    result = provider(t).get_movie(ProviderIds(imdb="tt0133093"))
    assert result.ok
    movie = result.value
    assert (movie.title, movie.year, movie.runtime_minutes) == ("The Matrix", 1999, 136)
    assert movie.ids.imdb == "tt0133093" and movie.ids.tmdb == 603
    assert movie.genres == ("Action", "Science Fiction")
    assert result.attempts == 2


def test_film_onbekend_imdb_is_not_found():
    t = FakeTransport().add("GET", "/3/find/tt9999999", resp(200, fixture("tmdb/find_none.json")))
    assert provider(t).get_movie(ProviderIds(imdb="tt9999999")).status is LookupStatus.NOT_FOUND


def test_film_zonder_ids_is_invalid_input():
    t = FakeTransport()
    assert provider(t).get_movie(ProviderIds()).status is LookupStatus.INVALID_INPUT
    assert t.requests == []


def test_film_404_is_not_found():
    t = FakeTransport().add("GET", "/3/movie/1", resp(404, {"status_code": 34}))
    assert provider(t).get_movie(ProviderIds(tmdb=1)).status is LookupStatus.NOT_FOUND


def test_serie_bevat_alle_ids():
    t = FakeTransport().add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
    series = provider(t).get_series(ProviderIds(tmdb=1396)).value
    assert series.ids.imdb == "tt0903747" and series.ids.tvdb == 81189 and series.ids.tmdb == 1396
    assert series.season_count == 5 and series.year == 2008


def test_seizoenen_gesorteerd_met_specials():
    t = FakeTransport().add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
    seasons = provider(t).get_seasons(ProviderIds(tmdb=1396)).value
    assert [s.number for s in seasons] == [0, 1, 2]
    assert seasons[1].episode_count == 7


def test_dvd_volgorde_niet_ondersteund_zonder_netwerk():
    t = FakeTransport()
    p = provider(t)
    assert p.get_seasons(ProviderIds(tmdb=1), SeasonOrder.DVD).status is LookupStatus.UNSUPPORTED
    assert p.get_episodes(ProviderIds(tmdb=1), 1, SeasonOrder.DVD).status is LookupStatus.UNSUPPORTED
    assert t.requests == []


def test_afleveringen_op_nummer_gesorteerd():
    t = FakeTransport().add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json")))
    eps = provider(t).get_episodes(ProviderIds(tmdb=1396), 1).value
    assert [(e.number, e.title) for e in eps] == [(1, "Pilot"), (2, "Cat's in the Bag...")]
    assert eps[0].aired == "2008-01-20" and eps[0].runtime_minutes == 58


def test_afleveringen_via_tvdb_id():
    t = (FakeTransport()
         .add("GET", "/3/find/81189", resp(200, {"tv_results": [{"id": 1396}], "movie_results": []}))
         .add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json"))))
    assert provider(t).get_episodes(ProviderIds(tvdb=81189), 1).ok
    assert t.requests[0].params["external_source"] == "tvdb_id"


def test_geweigerde_sleutel(caplog):
    caplog.set_level(logging.DEBUG)
    t = FakeTransport().add("GET", "/3/configuration", resp(401, fixture("tmdb/error_401.json")))
    result = provider(t).check()
    assert result.status is LookupStatus.AUTH_FAILED
    assert "TOKEN-GEHEIM" not in caplog.text and "TOKEN-GEHEIM" not in result.message


def test_check_ok():
    t = FakeTransport().add("GET", "/3/configuration", resp(200, {"images": {"base_url": "x"}}))
    assert provider(t).check().ok


def test_retries_tellen_alleen_herhalingen():
    t = (FakeTransport()
         .add("GET", "/3/find/tt0133093", resp(200, fixture("tmdb/find_movie.json")))
         .add("GET", "/3/movie/603", resp(200, fixture("tmdb/movie.json"))))
    result = provider(t).get_movie(ProviderIds(imdb="tt0133093"))
    assert result.attempts == 2 and result.retries == 0  # twee verschillende verzoeken, geen herhaling

    t = FakeTransport().add("GET", "/3/movie/603", resp(503), resp(200, fixture("tmdb/movie.json")))
    result = provider(t).get_movie(ProviderIds(tmdb=603))
    assert result.ok and result.attempts == 2 and result.retries == 1
