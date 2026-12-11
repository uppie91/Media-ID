"""TVMaze: serie op ID (nooit op titel), seizoen-ID's, geen seizoen 0, limiet."""

from __future__ import annotations

from media_tools.domain.models import LookupStatus, MediaKind, ProviderIds, SeasonOrder
from media_tools.infrastructure.providers.tvmaze import TVMazeProvider
from tests.fakes import FakeTransport, fixture, make_http, resp

BB = ProviderIds(imdb="tt0903747", tvdb=81189)


def provider(t):
    return TVMazeProvider(make_http(t, "tvmaze"))


def test_check_zonder_sleutel():
    t = FakeTransport().add("GET", "/shows/1", resp(200, {"id": 1, "name": "Under the Dome"}))
    result = provider(t).check()
    assert result.ok and "geen sleutel" in result.value


def test_serie_via_imdb_lookup():
    t = FakeTransport().add("GET", "/lookup/shows", resp(200, fixture("tvmaze/show.json")))
    series = provider(t).get_series(BB).value
    assert series.ids == ProviderIds(imdb="tt0903747", tvdb=81189, tvmaze=169)
    assert series.title == "Breaking Bad" and series.year == 2008
    assert t.requests[0].params == {"imdb": "tt0903747"}


def test_valt_terug_op_tvdb_als_imdb_onbekend_is():
    def lookup(request):
        if "imdb" in request.params:
            return resp(404, {"name": "Not Found"})
        return resp(200, fixture("tvmaze/show.json"))
    t = FakeTransport().add("GET", "/lookup/shows", lookup)
    assert provider(t).get_series(BB).value.ids.tvmaze == 169
    assert [r.params for r in t.requests] == [{"imdb": "tt0903747"}, {"thetvdb": 81189}]


def test_zonder_id_niet_op_titel_gokken():
    t = FakeTransport()
    assert provider(t).get_series(ProviderIds(tmdb=1396)).status is LookupStatus.UNSUPPORTED
    assert t.requests == []


def test_andere_imdb_in_antwoord_is_onverwacht():
    t = FakeTransport().add("GET", "/lookup/shows", resp(200, fixture("tvmaze/show.json")))
    assert provider(t).get_series(ProviderIds(imdb="tt0000001")).status is LookupStatus.INVALID_RESPONSE


def test_seizoenen_met_eigen_id():
    t = (FakeTransport()
         .add("GET", "/shows/169", resp(200, fixture("tvmaze/show.json")))
         .add("GET", "/shows/169/seasons", resp(200, fixture("tvmaze/seasons.json"))))
    seasons = provider(t).get_seasons(ProviderIds(tvmaze=169)).value
    assert [(s.number, s.provider_season_id, s.episode_count, s.year) for s in seasons] == [(1, 646, 7, 2008), (2, 647, 13, 2009)]
    assert provider(t).get_seasons(ProviderIds(tvmaze=169), SeasonOrder.DVD).status is LookupStatus.UNSUPPORTED


def test_afleveringen_en_geen_seizoen_0():
    t = (FakeTransport()
         .add("GET", "/shows/169", resp(200, fixture("tvmaze/show.json")))
         .add("GET", "/shows/169/episodes", resp(200, fixture("tvmaze/episodes.json"))))
    eps = provider(t).get_episodes(ProviderIds(tvmaze=169), 1).value
    assert [(e.number, e.title) for e in eps] == [(1, "Pilot"), (2, "Cat's in the Bag...")]
    assert provider(t).get_episodes(ProviderIds(tvmaze=169), 0).status is LookupStatus.UNSUPPORTED


def test_zoeken_alleen_series_en_jaarfilter():
    t = FakeTransport().add("GET", "/search/shows", resp(200, fixture("tvmaze/search_shows.json")))
    p = provider(t)
    assert p.search(MediaKind.MOVIE, "Breaking Bad").status is LookupStatus.UNSUPPORTED
    assert [c.ids.tvmaze for c in p.search(MediaKind.SERIES, "Breaking Bad").value] == [169, 99999]
    assert [c.ids.tvmaze for c in p.search(MediaKind.SERIES, "Breaking Bad", 2008).value] == [169]


def test_limiet_429_wordt_herhaald_en_gemeld():
    t = FakeTransport().add("GET", "/lookup/shows", resp(429, {}, {"Retry-After": "1"}))
    result = provider(t).get_series(BB)
    assert result.status is LookupStatus.RATE_LIMITED and result.attempts == 3


def test_limiet_429_herstelt_na_herhaling():
    t = FakeTransport().add("GET", "/lookup/shows", resp(429, {}), resp(200, fixture("tvmaze/show.json")))
    result = provider(t).get_series(BB)
    assert result.ok and result.retries == 1
