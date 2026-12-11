"""Afleveringen per seizoen: samenvoegen per nummer, titels in originele taal, ID's per provider."""

from __future__ import annotations

import io
import json

from media_tools.application.services.episode_service import EpisodeService
from media_tools.application.services.season_service import SeasonIdentification
from media_tools.cli import main
from media_tools.domain.models import (
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
)
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpRequest
from media_tools.infrastructure.providers.tmdb import TMDbProvider
from tests.fakes import FakeTransport, fast_service, fixture, make_http, resp
from tests.unit.test_identification import NOT_FOUND
from tests.unit.test_seasons import breaking_bad

KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")
IDS = ProviderIds(imdb="tt0386180", tmdb=1, tvdb=2, tvmaze=3)
TV, TM, OM, MZ = ProviderName.TVDB, ProviderName.TMDB, ProviderName.OMDB, ProviderName.TVMAZE


def ep(p, n, title, aired=None, pid=None, imdb=None, season=1, language=None):
    return EpisodeRecord(p, season, n, title, aired, provider_episode_id=pid, imdb=imdb, language=language)


class StubQueries:
    def __init__(self, results):
        self.results = results

    def episodes(self, ids, season, order=SeasonOrder.OFFICIAL, only=None, cancel=None):
        return self.results


def season(number=1, year=1996):
    records = {TV: SeasonRecord(TV, number, SeasonOrder.OFFICIAL, 500, year=year)}
    return SeasonIdentification(number, "specials" if number == 0 else "regulier", SeasonOrder.OFFICIAL, IDS,
                                LookupStatus.FOUND, ids={TV: 500}, records=records)


def ok(p, *eps):
    return LookupResult(p, LookupStatus.FOUND, tuple(eps))


def baantjer():
    return {
        TV: ok(TV, ep(TV, 1, "De Cock en de moord op de hoer", "1995-10-03", 101), ep(TV, 2, "De Cock en de dode tandarts", "1995-10-10", 102)),
        TM: ok(TM, ep(TM, 1, "De Cock en de moord op de hoer", "1995-10-03", 201, language="nl"),
               ep(TM, 2, "De Cock en de dode tandarts", "1995-10-10", 202, language="nl")),
        MZ: ok(MZ, ep(MZ, 1, "The Murder of the Whore", "1995-10-03", 301), ep(MZ, 2, "The Dead Dentist", "1995-10-12", 302)),
        OM: ok(OM, ep(OM, 1, "Episode #1.1", "1995-10-03", imdb="tt0000101"), ep(OM, 2, "Episode #1.2", "1995-10-10", imdb="tt0000102")),
    }


def test_titel_uit_tvdb_in_originele_taal_en_alle_ids():
    r = EpisodeService(StubQueries(baantjer())).episodes(season())
    assert r.status is LookupStatus.FOUND and r.year == 1996 and r.language == "nl"
    first = r.lines[0]
    assert first.title == "De Cock en de moord op de hoer" and first.title_source is TV
    assert first.ids == {"tvdb": 101, "tmdb": 201, "tvmaze": 301, "imdb": "tt0000101"}
    assert not first.issues  # Engelse titel bij TVMaze is geen afwijking


def test_tmdb_als_tvdb_geen_titel_heeft():
    results = baantjer()
    results[TV] = ok(TV, ep(TV, 1, None, "1995-10-03", 101), ep(TV, 2, None, "1995-10-10", 102))
    r = EpisodeService(StubQueries(results)).episodes(season())
    assert r.lines[0].title_source is TM and r.lines[0].title == "De Cock en de moord op de hoer"


def test_uitzenddatum_meer_dan_een_dag_anders_wordt_gemeld():
    r = EpisodeService(StubQueries(baantjer())).episodes(season())
    assert any("uitzenddatum verschilt" in i for i in r.lines[1].issues)


def test_ontbrekende_aflevering_en_telling():
    results = baantjer()
    results[TV] = ok(TV, ep(TV, 1, "De Cock en de moord op de hoer", "1995-10-03", 101))
    r = EpisodeService(StubQueries(results)).episodes(season())
    assert "ontbreekt bij tvdb" in r.lines[1].issues
    assert any("aantal afleveringen verschilt: tvdb 1, tmdb 2, tvmaze 2, omdb 2" in w for w in r.warnings)


DW = ProviderIds(imdb="tt0436992", tmdb=57243, tvdb=78804, tvmaze=210)


def special(n, title, aired, pid, runtime):
    return EpisodeRecord(TV, 0, n, title, aired, runtime_minutes=runtime, provider_episode_id=pid)


def maze_special(title, aired, kind, pid, runtime=None):
    return EpisodeRecord(MZ, 0, 0, title, aired, runtime_minutes=runtime, provider_episode_id=pid, special_type=kind)


class FakeMaze:
    def __init__(self, result):
        self.result = result

    def get_specials(self, ids, cancel=None):
        return self.result


class SpecialsQueries(StubQueries):
    def __init__(self, results, maze):
        super().__init__(results)
        self.maze = maze

    def provider(self, name):
        return self.maze if name is MZ else None


def dw_specials(maze_result):
    results = {
        TV: ok(TV, special(1, "Children in Need: Born Again", "2005-11-18", 900, 8),
               special(2, "The Christmas Invasion", "2005-12-25", 311603, 59),
               special(3, "Attack of the Graske", "2005-12-25", 901, 14),
               special(5, "The Infinite Quest", "2007-06-30", 902, 47)),
        TM: ok(TM, ep(TM, 7, "The Christmas Invasion", "2005-12-25", 1001, season=0, language="en"),
               ep(TM, 1, "Born Again", "2005-11-18", 1000, season=0)),
        OM: LookupResult(OM, LookupStatus.UNSUPPORTED, None, "OMDb kent geen seizoen 0"),
        MZ: LookupResult(MZ, LookupStatus.UNSUPPORTED, None, "geen seizoen 0"),
    }
    return SpecialsQueries(results, FakeMaze(maze_result))


MAZE_OK = LookupResult(MZ, LookupStatus.FOUND, (
    maze_special("Born Again", "2005-11-18", "significant_special", 50),
    maze_special("The Christmas Invasion", "2005-12-25", "significant_special", 51, 60),
    maze_special("Attack of the Graske", "2005-12-25", "insignificant_special", 52, 14),
    maze_special("The Infinite Quest", "2007-06-30", "significant_special", 53, 47),
))


def dw_season():
    s = season(0, 2005)
    return SeasonIdentification(0, "specials", SeasonOrder.OFFICIAL, DW, LookupStatus.FOUND, ids=s.ids, records=s.records)


def test_specials_alleen_echte_met_tvdb_nummering_en_gekoppelde_ids():
    r = EpisodeService(dw_specials(MAZE_OK)).episodes(dw_season())
    assert [ln.number for ln in r.lines] == [2]
    line = r.lines[0]
    assert line.ids == {"tvdb": 311603, "tmdb": 1001, "tvmaze": 51}  # TMDb nummert hem E07: koppeling op datum/titel
    assert r.language == "en"
    reasons = {ln.number: ln.note for ln in r.extras}
    assert reasons[1] == "korter dan 40 min"
    assert reasons[3] == "korter dan 40 min"
    assert reasons[5].startswith("handmatig uitgesloten: tekenfilm")  # The Infinite Quest
    assert any("1 echte specials; 3 extra's" in n for n in r.notes)
    assert any("The Infinite Quest: handmatig uitgesloten" in n for n in r.notes)


def test_specials_zonder_tvmaze_niet_gefilterd_maar_gemeld():
    r = EpisodeService(dw_specials(LookupResult(MZ, LookupStatus.UNAVAILABLE, None, "time-out"))).episodes(dw_season())
    assert len(r.lines) == 4 and not r.extras
    assert any("TVMaze niet beschikbaar" in w for w in r.warnings)


def test_handmatige_uitzondering_wordt_toegepast_en_gemeld():
    from media_tools.application.services.specials import classify

    tv = (special(5, "The Infinite Quest", "2007-06-30", 902, 47), special(9, "Kort", "2008-01-01", 903, 5))
    mz = (maze_special("The Infinite Quest", "2007-06-30", "significant_special", 53, 47),)
    overrides = {"uitsluiten": [{"titel": "The Infinite Quest", "jaar": 2007, "reden": "test"}],
                 "toevoegen": [{"titel": "Kort", "reden": "toch special"}]}
    verdicts = {v.episode.number: v for v in classify(tv, mz, (), overrides)}
    assert not verdicts[5].is_special and verdicts[5].reason == "handmatig uitgesloten: test"
    assert verdicts[9].is_special and verdicts[9].reason == "handmatig toegevoegd: toch special"


def test_cli_toont_extras_met_reden():
    from media_tools.cli import _print_episodes

    r = EpisodeService(dw_specials(MAZE_OK)).episodes(dw_season())
    out = io.StringIO()
    _print_episodes("Doctor Who (2005)", r, out, show_extras=True)
    text = out.getvalue()
    assert "1 special" in text and "Extra's in seizoen 0 (3)" in text
    assert "handmatig uitgesloten: tekenfilm" in text
    assert "korter dan 40 min" in text
    out = io.StringIO()
    _print_episodes("Doctor Who (2005)", r, out)
    assert "Extra's in seizoen 0" not in out.getvalue() and "tonen met --extras" in out.getvalue()


def test_niets_gevonden_geeft_status_door():
    results = {TV: LookupResult(TV, LookupStatus.UNAVAILABLE, None, "time-out")}
    assert EpisodeService(StubQueries(results)).episodes(season()).status is LookupStatus.UNAVAILABLE


# --- TMDb vraagt titels in de originele taal ------------------------------------

def test_tmdb_afleveringen_in_originele_taal():
    t = (FakeTransport()
         .add("GET", "/3/tv/1396", resp(200, {**fixture("tmdb/tv.json"), "original_language": "nl"}))
         .add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json"))))
    eps = TMDbProvider(make_http(t, "tmdb"), token="t").get_episodes(ProviderIds(tmdb=1396), 1).value
    season_call = [r for r in t.requests if r.url.endswith("/season/1")][0]
    assert season_call.params["language"] == "nl"
    assert all(e.language == "nl" for e in eps)


# --- CLI ------------------------------------------------------------------------

def tvdb_pages(request: HttpRequest):
    page = request.params.get("page", 0)
    return resp(200, fixture("tvdb/episodes_s1_page0.json" if page == 0 else "tvdb/episodes_s1_page1.json"))


def omdb(request: HttpRequest):
    p = request.params
    if p.get("i") == "tt0903747" and "Season" in p:
        return resp(200, fixture("omdb/season_1.json"))
    if p.get("i") == "tt0903747":
        return resp(200, fixture("omdb/series.json"))
    return resp(200, NOT_FOUND)


def transport():
    return (breaking_bad()
            .add("GET", "/", omdb)
            .add("GET", "/v4/series/81189/episodes/official", tvdb_pages)
            .add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json")))
            .add("GET", "/shows/169/episodes", resp(200, fixture("tvmaze/episodes.json"))))


def run(argv, answers=()):
    out = io.StringIO()
    answers = list(answers)
    code = main(argv, service=fast_service(KEYS, transport()), out=out, ask=(lambda q: answers.pop(0)) if answers else None)
    return code, out.getvalue()


def test_cli_kies_seizoen_met_volgnummer():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--afleveringen"], answers=["2"])
    assert code == 0
    assert "vnr" in out  # eerst de seizoenenlijst met volgnummers
    assert "Seizoen:  1  (2008)" in out
    assert "Seizoen-ID's: tvdb=30273  tmdb=3577  tvmaze=646" in out
    assert "Taal:     en" in out
    row = next(line for line in out.splitlines() if "Pilot" in line).split()
    assert row[:2] == ["1", "Pilot"] and "349232" in row and "62085" in row and "12192" in row and "tt0959621" in row


def test_cli_direct_met_seizoen_en_json():
    code, out = run(["query", "serie", "--imdb", "tt0903747", "--afleveringen", "--seizoen", "1", "--json"])
    assert code == 0
    data = json.loads(out)
    lines = data["afleveringen"]["lines"]
    assert [ln["number"] for ln in lines] == [1, 2]
    assert lines[1]["ids"] == {"tvdb": 349235, "tmdb": 62086, "tvmaze": 12193, "imdb": "tt1054724"}


def test_cli_zonder_terminal_vraagt_om_seizoen():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--afleveringen"])
    assert code == 1 and "--seizoen N" in out


def test_cli_ongeldig_volgnummer():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--afleveringen"], answers=["99"])
    assert code == 1 and "geen geldig volgnummer" in out


# --- seizoen 0 alleen in de keuzelijst als er echte specials zijn -----------------

def _overview(with_tvdb_s0=True):
    from media_tools.application.services.season_service import SeasonOverview, SeasonRow

    tv0 = (SeasonRecord(TV, 0, SeasonOrder.OFFICIAL, 500),) if with_tvdb_s0 else ()
    rows = (SeasonRow(0, "specials", {TV: tv0, TM: (SeasonRecord(TM, 0, SeasonOrder.OFFICIAL, 600),)}),
            SeasonRow(1, "regulier", {TV: (SeasonRecord(TV, 1, SeasonOrder.OFFICIAL, 501),), TM: (SeasonRecord(TM, 1, SeasonOrder.OFFICIAL, 601),)}))
    results = {TV: LookupResult(TV, LookupStatus.FOUND, ()), TM: LookupResult(TM, LookupStatus.FOUND, ())}
    return SeasonOverview(SeasonOrder.OFFICIAL, DW, rows, results)


class FakeSeasons:
    def season(self, ids, number, order=SeasonOrder.OFFICIAL, cancel=None):
        return dw_season()


def test_keuzelijst_zonder_seizoen_0_als_tvdb_het_niet_heeft():
    from media_tools.cli import _without_empty_specials

    o = _without_empty_specials(_overview(with_tvdb_s0=False), FakeSeasons(), dw_specials(MAZE_OK))
    assert [r.number for r in o.rows] == [1]
    assert any("TVDB heeft geen seizoen 0" in n for n in o.notes)


def test_keuzelijst_zonder_seizoen_0_als_er_alleen_extras_zijn():
    from media_tools.cli import _without_empty_specials

    service = dw_specials(MAZE_OK)
    service.results = {**service.results, TV: ok(TV, special(1, "Children in Need: Born Again", "2005-11-18", 900, 8))}
    o = _without_empty_specials(_overview(), FakeSeasons(), service)
    assert [r.number for r in o.rows] == [1]
    assert any("alleen extra's (1)" in n for n in o.notes)


def test_keuzelijst_houdt_seizoen_0_met_echte_specials():
    from media_tools.cli import _without_empty_specials

    o = _without_empty_specials(_overview(), FakeSeasons(), dw_specials(MAZE_OK))
    assert [r.number for r in o.rows] == [0, 1]
