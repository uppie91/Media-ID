from __future__ import annotations

from media_tools.domain.models import LookupStatus, MediaKind, ProviderIds, SeasonOrder
from media_tools.infrastructure.providers.omdb import OMDbProvider
from tests.fakes import FakeTransport, fixture, make_http, resp


def provider(t):
    return OMDbProvider(make_http(t, "omdb"), api_key="KEY-GEHEIM")


def omdb(*replies):
    t = FakeTransport()
    return t.add("GET", "/", *replies) if replies else t


def test_zoeken_geeft_imdb_ids():
    t = omdb(resp(200, fixture("omdb/search_movie.json")))
    result = provider(t).search(MediaKind.MOVIE, "The Matrix", 1999)
    assert [c.ids.imdb for c in result.value] == ["tt0133093", "tt0234215"]
    params = t.requests[0].params
    assert params["s"] == "The Matrix" and params["type"] == "movie" and params["y"] == 1999


def test_response_false_not_found():
    t = omdb(resp(200, fixture("omdb/not_found.json")))
    assert provider(t).search(MediaKind.MOVIE, "zzz").status is LookupStatus.NOT_FOUND


def test_ongeldige_sleutel_bij_http_200():
    t = omdb(resp(200, fixture("omdb/invalid_key.json")))
    result = provider(t).get_movie(ProviderIds(imdb="tt0133093"))
    assert result.status is LookupStatus.AUTH_FAILED
    assert "KEY-GEHEIM" not in result.message


def test_daglimiet():
    t = omdb(resp(401, fixture("omdb/limit.json")))
    assert provider(t).get_movie(ProviderIds(imdb="tt0133093")).status is LookupStatus.RATE_LIMITED


def test_film_details():
    t = omdb(resp(200, fixture("omdb/movie.json")))
    movie = provider(t).get_movie(ProviderIds(imdb="tt0133093")).value
    assert (movie.title, movie.year, movie.runtime_minutes, movie.rating, movie.votes) == ("The Matrix", 1999, 136, 8.7, 2_100_000)
    assert movie.genres == ("Action", "Sci-Fi")


def test_film_zonder_imdb_is_unsupported():
    t = omdb()
    assert provider(t).get_movie(ProviderIds(tmdb=603)).status is LookupStatus.UNSUPPORTED
    assert t.requests == []


def test_ongeldig_imdb_is_invalid_input():
    t = omdb()
    assert provider(t).get_series(ProviderIds(imdb="abc")).status is LookupStatus.INVALID_INPUT


def test_verkeerd_type_is_not_found():
    t = omdb(resp(200, fixture("omdb/series.json")))
    result = provider(t).get_movie(ProviderIds(imdb="tt0903747"))
    assert result.status is LookupStatus.NOT_FOUND
    assert "series" in result.message


def test_serie_jaarbereik_en_seizoenen():
    t = omdb(resp(200, fixture("omdb/series.json")))
    series = provider(t).get_series(ProviderIds(imdb="tt0903747")).value
    assert series.year == 2008 and series.season_count == 5


def test_seizoenen_uit_total_seasons():
    t = omdb(resp(200, fixture("omdb/series.json")))
    seasons = provider(t).get_seasons(ProviderIds(imdb="tt0903747")).value
    assert [s.number for s in seasons] == [1, 2, 3, 4, 5]


def test_afleveringen_slaan_onbruikbare_regels_over():
    t = omdb(resp(200, fixture("omdb/season_1.json")))
    eps = provider(t).get_episodes(ProviderIds(imdb="tt0903747"), 1).value
    assert [(e.number, e.aired, e.imdb) for e in eps] == [(1, "2008-01-20", "tt0959621"), (2, "2008-01-27", "tt1054724")]
    assert t.requests[0].params["Season"] == 1


def test_specials_en_dvd_niet_bij_omdb():
    t = omdb()
    p = provider(t)
    assert p.get_episodes(ProviderIds(imdb="tt0903747"), 0).status is LookupStatus.INVALID_INPUT
    assert p.get_episodes(ProviderIds(imdb="tt0903747"), 1, SeasonOrder.DVD).status is LookupStatus.UNSUPPORTED
    assert t.requests == []
