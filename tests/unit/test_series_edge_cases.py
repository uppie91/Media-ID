"""Randgevallen voor series: remakes, landversies, jaarfilters, afwijkende koppelingen."""

from __future__ import annotations

import io

from media_tools.application.services.comparison import compare_episodes, compare_seasons
from media_tools.application.services.identification_service import (
    Identification,
    IdentificationService,
    choose_candidate,
    consistency_warnings,
)
from media_tools.cli import main
from media_tools.diagnostics.series_check import evaluate, load_cases, run_series_check
from media_tools.domain.models import (
    Candidate,
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    MediaKind,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
    SeriesRecord,
)
from media_tools.domain.titles import qualifier_year, split_title_qualifier, titles_match
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpRequest
from tests.fakes import FakeTransport, fast_service, fixture, resp

KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")
TVDB, TMDB, OMDB = ProviderName.TVDB, ProviderName.TMDB, ProviderName.OMDB


def tv(title, year, provider=TVDB, **ids):
    return Candidate(provider, MediaKind.SERIES, title, year, ProviderIds(**ids))


# --- titels met achtervoegsel ----------------------------------------------------

def test_achtervoegsel_wordt_afgesplitst():
    assert split_title_qualifier("Doctor Who (2005)") == ("Doctor Who", "2005")
    assert split_title_qualifier("Shameless (US)") == ("Shameless", "US")
    assert split_title_qualifier("(500) Days of Summer") == ("(500) Days of Summer", None)
    assert qualifier_year("Doctor Who (2005)") == 2005 and qualifier_year("Shameless (US)") is None


def test_titel_met_achtervoegsel_matcht():
    assert titles_match("Doctor Who (2005)", "Doctor Who")
    assert titles_match("Shameless (US)", "Shameless")
    assert not titles_match("Cosmos: A Spacetime Odyssey", "Cosmos")


def test_remake_kiest_op_jaar_uit_achtervoegsel():
    cands = (tv("Doctor Who", 1963, tvdb=76107), tv("Doctor Who (2005)", None, tvdb=78804))
    assert choose_candidate(cands, "Doctor Who", 2005).chosen.ids.tvdb == 78804
    assert choose_candidate(cands, "Doctor Who", 1963).chosen.ids.tvdb == 76107


def test_remake_zonder_jaar_kiest_niet():
    cands = (tv("Doctor Who", 1963), tv("Doctor Who", 2005))
    choice = choose_candidate(cands, "Doctor Who", None)
    assert choice.chosen is None and len(choice.options) == 2


def test_landversies_zonder_jaar_kiezen_niet():
    cands = (tv("Shameless", 2004), tv("Shameless (US)", 2011))
    assert choose_candidate(cands, "Shameless", None).chosen is None
    assert choose_candidate(cands, "Shameless", 2011).chosen.title == "Shameless (US)"


def test_andere_serie_met_langere_titel_telt_niet():
    cands = (tv("Cosmos: A Spacetime Odyssey", 2014), tv("Cosmos", 1980))
    assert choose_candidate(cands, "Cosmos", 2014).chosen is None
    assert choose_candidate(cands, "Cosmos", 1980).chosen.year == 1980


# --- opnieuw zoeken zonder jaar -------------------------------------------------

def test_strikt_jaarfilter_wordt_opgevangen():
    """TMDb filtert op first_air_date_year; met een jaar dat 1 afwijkt komt er niets terug."""
    def tmdb_search(request: HttpRequest):
        if "first_air_date_year" in request.params:
            return resp(200, {"results": []})
        return resp(200, fixture("tmdb/search_tv.json"))

    t = (FakeTransport()
         .add("GET", "/3/search/tv", tmdb_search)
         .add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
         .add("GET", "/", resp(200, fixture("omdb/series.json")))
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/search", resp(200, {"data": []}))
         .add("GET", "/v4/series/81189/extended", resp(200, fixture("tvdb/series_extended.json"))))
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.SERIES, "Breaking Bad", 2009)
    assert result.chosen is not None and result.chosen.ids.tmdb == 1396
    assert result.ids.tvdb == 81189
    assert any("zonder jaar" in n for n in result.notes)


# --- consistentie tussen providers ----------------------------------------------

def _series(provider, year, **ids):
    return LookupResult(provider, LookupStatus.FOUND, SeriesRecord(provider, "X", year, ProviderIds(**ids)))


def test_waarschuwing_bij_andere_koppeling_en_jaar():
    chosen = tv("X", 2005, provider=TMDB, tmdb=1)
    details = {TMDB: _series(TMDB, 2005, tmdb=1, imdb="tt0436992", tvdb=78804),
               TVDB: _series(TVDB, 1963, tvdb=78804, imdb="tt0056751")}
    warnings = list(consistency_warnings(chosen, ProviderIds(imdb="tt0436992", tmdb=1, tvdb=78804), details))
    assert any("imdb=tt0056751" in w for w in warnings)
    assert any("jaar 1963" in w for w in warnings)


def test_geen_waarschuwing_als_alles_klopt():
    chosen = tv("X", 2008, provider=TMDB, tmdb=1396)
    details = {TMDB: _series(TMDB, 2008, tmdb=1396, imdb="tt0903747", tvdb=81189),
               TVDB: _series(TVDB, 2008, tvdb=81189, imdb="tt0903747")}
    assert list(consistency_warnings(chosen, ProviderIds(imdb="tt0903747", tmdb=1396, tvdb=81189), details)) == []


# --- vergelijken ----------------------------------------------------------------

def _eps(provider, *items):
    return LookupResult(provider, LookupStatus.FOUND, tuple(EpisodeRecord(provider, 1, n, t, a) for n, t, a in items))


def test_vergelijk_afleveringen_markeert_verschillen():
    rows = compare_episodes({
        TVDB: _eps(TVDB, (1, "Serenity", "2002-12-20"), (2, "The Train Job", "2002-09-20")),
        TMDB: _eps(TMDB, (1, "The Train Job", "2002-09-20"), (2, "Bushwhacked", "2002-09-27")),
        OMDB: LookupResult(OMDB, LookupStatus.UNSUPPORTED),
    })
    assert [r.number for r in rows] == [1, 2]
    assert "titel verschilt" in rows[0].issues and "uitzenddatum verschilt" in rows[0].issues
    assert OMDB not in rows[0].by_provider


def test_vergelijk_ontbrekende_aflevering():
    rows = compare_episodes({TVDB: _eps(TVDB, (1, "A", None), (2, "B", None)), TMDB: _eps(TMDB, (1, "A", None))})
    assert rows[1].issues == ("ontbreekt bij tmdb",)
    assert rows[0].issues == ()


def test_vergelijk_seizoenen():
    def seasons(provider, *nums):
        return LookupResult(provider, LookupStatus.FOUND, tuple(SeasonRecord(provider, n, SeasonOrder.OFFICIAL) for n in nums))
    notes = compare_seasons({TVDB: seasons(TVDB, 0, 1, 2), TMDB: seasons(TMDB, 0, 1, 2), OMDB: seasons(OMDB, 1, 2)})
    assert notes == ["omdb mist seizoen(en) [0]"]


def _bb_transport():
    return (FakeTransport()
            .add("GET", "/3/search/tv", resp(200, fixture("tmdb/search_tv.json")))
            .add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
            .add("GET", "/3/find/tt0903747", resp(200, {"tv_results": [{"id": 1396}], "movie_results": []}))
            .add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json")))
            .add("GET", "/", lambda r: resp(200, fixture("omdb/season_1.json" if "Season" in r.params else "omdb/series.json")))
            .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
            .add("GET", "/v4/search", resp(200, fixture("tvdb/search_series.json")))
            .add("GET", "/v4/search/remoteid/tt0903747", resp(200, fixture("tvdb/remoteid.json")))
            .add("GET", "/v4/series/81189/extended", resp(200, fixture("tvdb/series_extended.json")))
            .add("GET", "/v4/series/81189/episodes/official", resp(200, fixture("tvdb/episodes_s1_page1.json"))))


def test_cli_afleveringen_vergelijk():
    out = io.StringIO()
    code = main(["query", "afleveringen", "--imdb", "tt0903747", "--seizoen", "1", "--vergelijk"],
                service=fast_service(KEYS, _bb_transport()), out=out)
    text = out.getvalue()
    assert code == 0
    assert "ID's: imdb=tt0903747 tmdb=1396 tvdb=81189" in text
    assert "ontbreekt bij tvdb" in text  # TVDB-fixture bevat alleen aflevering 2
    assert "afleveringen vergeleken" in text


def test_cli_seizoenen_vult_ids_aan_en_vergelijkt():
    out = io.StringIO()
    main(["query", "seizoenen", "--tvdb", "81189"], service=fast_service(KEYS, _bb_transport()), out=out)
    text = out.getvalue()
    assert "imdb=tt0903747" in text and "[OMDB] OK" in text
    assert "omdb mist seizoen(en) [0]" in text


# --- live-controlelijst -----------------------------------------------------------

def test_ingebouwde_lijst_is_geldig():
    cases = load_cases()
    assert len(cases) >= 20
    assert all("titel" in c for c in cases)


def _ident(chosen=None, ids=ProviderIds(), warnings=()):
    status = LookupStatus.FOUND if chosen else LookupStatus.NOT_FOUND
    return Identification(MediaKind.SERIES, "x", None, status, ids, chosen, (), {}, {}, (), warnings)


def test_evaluate():
    good = _ident(tv("Breaking Bad", 2008), ProviderIds(imdb="tt0903747", tvdb=81189))
    assert evaluate({"verwacht": {"imdb": "tt0903747", "tvdb": 81189}}, good).verdict == "OK"
    assert evaluate({"verwacht": {"imdb": "tt0000001"}}, good).verdict == "FOUT"
    assert evaluate({"verwacht": {"geen_keuze": True}}, good).verdict == "FOUT"
    assert evaluate({"verwacht": {"geen_keuze": True}}, _ident()).verdict == "OK"
    assert evaluate({}, good).verdict == "INFO"
    assert evaluate({"verwacht": {"imdb": "tt0903747"}}, _ident(tv("B", 2008), ProviderIds(imdb="tt0903747"), ("w",))).verdict == "LET OP"


def test_controle_draait_met_eigen_bestand(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text('{"cases": [{"titel": "Breaking Bad", "jaar": 2008, "verwacht": {"imdb": "tt0903747", "tvdb": 81189}}]}', encoding="utf-8")
    out = io.StringIO()
    code = run_series_check(fast_service(KEYS, _bb_transport()), out, path)
    assert code == 0, out.getvalue()
    assert "[OK    ] Breaking Bad (2008)" in out.getvalue()


def test_twijfel_bij_tmdb_laat_tvdb_niet_stil_kiezen():
    """'Leverage' zonder jaar: TMDb kent er meerdere, TVDB maar één. Dan moet de gebruiker kiezen."""
    t = (FakeTransport()
         .add("GET", "/3/search/tv", resp(200, {"results": [
             {"id": 7482, "name": "Leverage", "first_air_date": "2008-12-07"},
             {"id": 99999, "name": "Leverage", "first_air_date": "2019-01-01"}]}))
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/search", resp(200, {"data": [{"tvdb_id": "82339", "name": "Leverage", "year": "2008"}]}))
         .add("GET", "/", resp(200, fixture("omdb/not_found.json"))))
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.SERIES, "Leverage")
    assert result.chosen is None
    assert {c.ids.tmdb for c in result.options} == {7482, 99999}


def test_geen_titel_bij_tmdb_dan_mag_tvdb_kiezen():
    """'Dune' (2000): TMDb noemt hem 'Frank Herbert's Dune', TVDB 'Dune'. Dan mag TVDB kiezen."""
    t = (FakeTransport()
         .add("GET", "/3/search/tv", resp(200, {"results": [{"id": 19566, "name": "Frank Herbert's Dune", "first_air_date": "2000-12-03"}]}))
         .add("GET", "/3/find/79551", resp(200, {"tv_results": [{"id": 19566}], "movie_results": []}))
         .add("GET", "/3/tv/19566", resp(200, {"id": 19566, "name": "Frank Herbert's Dune", "first_air_date": "2000-12-03",
                                               "external_ids": {"imdb_id": "tt0142032", "tvdb_id": 79551}}))
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/search", resp(200, {"data": [{"tvdb_id": "79551", "name": "Dune", "year": "2000"}]}))
         .add("GET", "/v4/series/79551/extended", resp(200, {"data": {"id": 79551, "name": "Dune", "year": "2000", "seasons": []}}))
         .add("GET", "/", resp(200, fixture("omdb/not_found.json"))))
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.SERIES, "Dune", 2000)
    assert result.chosen is not None and result.chosen.provider is TVDB
    assert result.ids.tmdb == 19566 and result.ids.imdb == "tt0142032"


def test_twijfel_bij_latere_bron_toont_kandidaten_van_die_bron():
    """TMDb kent de titel niet (andere naam), TVDB kent er twee: de lijst moet van TVDB komen."""
    t = (FakeTransport()
         .add("GET", "/3/search/tv", resp(200, {"results": [{"id": 1, "name": "Iets heel anders", "first_air_date": "2001-01-01"}]}))
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/search", resp(200, {"data": [
             {"tvdb_id": "11", "name": "Zelfde Naam", "year": "1990"},
             {"tvdb_id": "22", "name": "Zelfde Naam", "year": "2010"}]}))
         .add("GET", "/", resp(200, fixture("omdb/not_found.json"))))
    result = IdentificationService(fast_service(KEYS, t)).identify(MediaKind.SERIES, "Zelfde Naam")
    assert result.chosen is None
    assert {c.ids.tvdb for c in result.options} == {11, 22}
