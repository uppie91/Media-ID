"""Identificatie op titel: van zoekresultaat naar alle provider-ID's."""

from __future__ import annotations

import io

from media_tools.application.services.identification_service import IdentificationService, choose_candidate, merge_ids
from media_tools.cli import main
from media_tools.domain.models import Candidate, LookupStatus, MediaKind, ProviderIds, ProviderName
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpRequest
from tests.fakes import FakeTransport, fast_service, fixture, resp

KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")
NOT_FOUND = fixture("omdb/not_found.json")


def cand(title, year, tmdb=1, original=None):
    return Candidate(ProviderName.TMDB, MediaKind.MOVIE, title, year, ProviderIds(tmdb=tmdb), original_title=original)


def omdb_router(by_imdb: dict, by_search: dict):
    def handle(request: HttpRequest):
        p = request.params
        if "i" in p:
            return resp(200, by_imdb.get(p["i"], NOT_FOUND))
        return resp(200, by_search.get(p.get("s"), NOT_FOUND))
    return handle


def asterix_transport(omdb_search: dict | None = None) -> FakeTransport:
    """Situatie uit de praktijk: OMDb vindt de Engelse titel niet, TMDb wel."""
    return (FakeTransport()
            .add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_asterix.json")))
            .add("GET", "/3/movie/9929", resp(200, fixture("tmdb/movie_asterix.json")))
            .add("GET", "/", omdb_router({"tt0062687": fixture("omdb/movie_asterix.json")}, omdb_search or {}))
            .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json"))))


def test_asterix_krijgt_imdb_id_via_tmdb():
    t = asterix_transport()
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.MOVIE, "Asterix and Cleopatra", 1968)
    assert result.status is LookupStatus.FOUND
    assert result.ids == ProviderIds(imdb="tt0062687", tmdb=9929)
    assert result.details[ProviderName.OMDB].ok
    assert result.details[ProviderName.OMDB].value.rating == 6.9
    # OMDb is daarna op IMDb-ID bevraagd, niet nog eens op titel
    omdb_calls = [r.params for r in t.requests if r.url.startswith("https://www.omdbapi.com")]
    assert omdb_calls[-1]["i"] == "tt0062687"


def test_asterix_in_cli_toont_imdb_id():
    out = io.StringIO()
    code = main(["query", "film", "Asterix and Cleopatra", "--jaar", "1968"], service=fast_service(KEYS, asterix_transport()), out=out)
    text = out.getvalue()
    assert code == 0
    assert "Gevonden: Asterix and Cleopatra (1968)" in text
    assert "imdb=tt0062687 tmdb=9929" in text
    assert "[OMDB] OK" in text


def test_zonder_tmdb_valt_omdb_terug_op_titelvarianten():
    keys = Credentials(omdb_api_key="o")
    t = asterix_transport(omdb_search={"Asterix et Cleopatre": {"Search": [{"Title": "Astérix et Cléopâtre", "Year": "1968", "imdbID": "tt0062687", "Type": "movie"}], "Response": "True"}})
    result = IdentificationService(fast_service(keys, t)).identify(MediaKind.MOVIE, "Astérix et Cléopâtre", 1968)
    assert result.ids.imdb == "tt0062687"
    assert any("titelvariant" in n for n in result.notes)


def test_resolve_op_tmdb_id_vult_omdb_aan():
    t = asterix_transport()
    ids, details = IdentificationService(fast_service(KEYS, t)).resolve(MediaKind.MOVIE, ProviderIds(tmdb=9929))
    assert ids.imdb == "tt0062687"
    assert details[ProviderName.OMDB].ok
    assert details[ProviderName.TVDB].status is LookupStatus.UNSUPPORTED


def test_kiest_niet_bij_twijfel():
    choice = choose_candidate((cand("Dune", 1984, 1), cand("Dune", 2021, 2)), "Dune", None)
    assert choice.chosen is None and len(choice.options) == 2


def test_kiest_op_jaar():
    choice = choose_candidate((cand("Dune", 1984, 1), cand("Dune", 2021, 2)), "Dune", 2021)
    assert choice.chosen.ids.tmdb == 2


def test_jaar_mag_een_afwijken():
    choice = choose_candidate((cand("Asterix and Cleopatra", 1968),), "Asterix and Cleopatra", 1969)
    assert choice.chosen is not None and "1 af" in choice.reason


def test_originele_titel_telt_mee():
    choice = choose_candidate((cand("Asterix and Cleopatra", 1968, original="Astérix et Cléopâtre"),), "Asterix et Cleopatre", 1968)
    assert choice.chosen is not None


def test_andere_titel_ander_jaar_wordt_niet_gekozen():
    choice = choose_candidate((cand("Iets anders", 2001), cand("Nog iets", 2001)), "Asterix", 1968)
    assert choice.chosen is None


def test_merge_ids_overschrijft_nooit():
    merged = merge_ids(ProviderIds(imdb="tt0000001", tmdb=1), ProviderIds(imdb="tt0000002", tmdb=2, tvdb=3))
    assert merged == ProviderIds(imdb="tt0000001", tmdb=1, tvdb=3)


def test_serie_krijgt_tvdb_en_imdb():
    t = (FakeTransport()
         .add("GET", "/3/search/tv", resp(200, fixture("tmdb/search_tv.json")))
         .add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
         .add("GET", "/", omdb_router({"tt0903747": fixture("omdb/series.json")}, {}))
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/search", resp(200, fixture("tvdb/search_series.json")))
         .add("GET", "/v4/series/81189/extended", resp(200, fixture("tvdb/series_extended.json")))
         .add("GET", "/search/shows", resp(200, fixture("tvmaze/search_shows.json")))
         .add("GET", "/lookup/shows", resp(200, fixture("tvmaze/show.json"))))
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.SERIES, "Breaking Bad", 2008)
    assert result.ids == ProviderIds(imdb="tt0903747", tmdb=1396, tvdb=81189, tvmaze=169)
    assert all(result.details[p].ok for p in ProviderName)


def test_keuzelijst_bevat_vervolgdelen_maar_kiest_ze_nooit_zelf():
    cands = (cand("Dune", 1984, 841), cand("Dune", 2021, 438631), cand("Dune: Part Two", 2024, 693134),
             cand("Dune: Part Three", 2026, 1170608), cand("Dunkirk", 2017, 374720), cand("Children of Dune", 2003, 9))
    choice = choose_candidate(cands, "Dune", None)
    assert choice.chosen is None
    assert {c.ids.tmdb for c in choice.options} == {841, 438631, 693134, 1170608}
    # met jaar: alleen een gelijke titel wordt automatisch gekozen, geen vervolgdeel
    assert choose_candidate(cands, "Dune", 2024).chosen is None
    assert choose_candidate(cands, "Dune: Part Two", 2024).chosen.ids.tmdb == 693134
