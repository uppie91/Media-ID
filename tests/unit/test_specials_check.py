"""Diagnose echte specials vs extra's in seizoen 0 (Doctor Who-lijst van Jeroen)."""

from __future__ import annotations

import io
import json

from media_tools.diagnostics.specials_check import collect, load_cases, run_specials_check, score, verify_reference
from media_tools.domain.models import EpisodeRecord, LookupResult, LookupStatus, ProviderName
from media_tools.infrastructure.providers.tvdb import TVDBProvider
from media_tools.infrastructure.providers.tvmaze import TVMazeProvider
from media_tools.domain.models import ProviderIds
from tests.fakes import FakeTransport, fixture, make_http, resp

TV, TM, MZ = ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE


def tvdb(n, title, aired, pid, runtime=60, before=None, after=None):
    return EpisodeRecord(TV, 0, n, title, aired, runtime_minutes=runtime, provider_episode_id=pid,
                         airs_before_season=before, airs_before_episode=1 if before else None, airs_after_season=after)


def maze(title, aired, kind, runtime=None):
    return EpisodeRecord(MZ, 0, 0, title, aired, runtime_minutes=runtime, special_type=kind)


TVDB_S0 = (
    tvdb(1, "Doctor Who Confidential: A New Dimension", "2005-03-26", 900, runtime=45),
    tvdb(2, "The Christmas Invasion", "2005-12-25", 311603, before=2),
    tvdb(3, "Attack of the Graske", "2005-12-25", 901, runtime=10),
    tvdb(4, "The Runaway Bride", "2006-12-25", 306978, before=3),
    tvdb(5, "Time Crash", "2007-11-16", 902, runtime=8, after=3),
)
MAZE = (
    maze("The Christmas Invasion", "2005-12-25", "significant_special"),
    maze("Attack of the Graske", "2005-12-25", "insignificant_special"),
    maze("The Runaway Bride", "2006-12-25", "significant_special"),
    maze("Time Crash", "2007-11-16", "insignificant_special"),
)


def test_lijst_van_jeroen_staat_in_de_cases():
    case = next(c for c in load_cases() if c["titel"] == "Doctor Who")
    assert case["imdb"] == "tt0436992" and len(case["specials"]) == 23
    assert [s["nr"] for s in case["specials"]][:3] == [2, 4, 5]
    assert case["specials"][-1] == {"nr": 161, "titel": "The Power of the Doctor", "jaar": 2022, "tvdb": 9391096}
    assert len({s["tvdb"] for s in case["specials"] if s["tvdb"]}) == 22
    assert any(s["titel"] == "The Infinite Quest" and s["tvdb"] is None for s in case["specials"])


def test_tvmaze_koppeling_op_datum_en_titel():
    rows = collect(TVDB_S0, MAZE, (), {311603, 306978})
    by_nr = {r.episode.number: r for r in rows}
    assert by_nr[2].tvmaze.special_type == "significant_special"
    assert by_nr[3].tvmaze.special_type == "insignificant_special"  # zelfde datum, titel beslist
    assert by_nr[1].tvmaze is None


def test_zelfde_dag_zonder_titelmatch_wordt_niet_gekoppeld():
    only_one = (maze("The Christmas Invasion", "2005-12-25", "significant_special"),)
    by_nr = {r.episode.number: r for r in collect(TVDB_S0, only_one, (), set())}
    assert by_nr[2].tvmaze is not None and by_nr[3].tvmaze is None  # Graske niet aan Christmas Invasion


def test_andere_titel_zelfde_dag_koppelt_op_lengte():
    """Live gezien: 'The End of Time (1)' en een minisode van 3 min op dezelfde dag."""
    tv = (tvdb(16, "The End of Time (1)", "2009-12-25", 6101698, runtime=60, after=4),
          tvdb(171, "A Ghost Story for Christmas", "2009-12-25", 950, runtime=3, after=4))
    mz = (maze("The End of Time, Part One", "2009-12-25", "significant_special", runtime=60),
          maze("A Ghost Story for Christmas", "2009-12-25", "insignificant_special", runtime=3))
    by_nr = {r.episode.number: r for r in collect(tv, mz, (), {6101698})}
    assert by_nr[16].tvmaze_significant
    assert by_nr[171].tvmaze.special_type == "insignificant_special"


def test_te_groot_lengteverschil_koppelt_niet():
    tv = (tvdb(16, "The End of Time (1)", "2009-12-25", 1, runtime=60), tvdb(171, "Ghost", "2009-12-25", 2, runtime=3))
    mz = (maze("Iets anders", "2009-12-25", "significant_special", runtime=30),)
    assert all(r.tvmaze is None for r in collect(tv, mz, (), set()))


def test_regels_scoren():
    scores = {s.name[0]: s for s in score(collect(TVDB_S0, MAZE, (), {311603, 306978}))}
    assert scores["A"].kept == 2 and scores["A"].false_extra == 1  # Time Crash heeft ook een plek
    assert scores["B"].false_extra == 1  # Confidential is lang genoeg
    assert scores["C"].perfect and scores["D"].perfect and scores["E"].perfect


class StubService:
    providers = ()

    def __init__(self):
        t = FakeTransport().add("GET", "/shows/210/episodes", resp(200, [
            {"id": 1, "name": "The Christmas Invasion", "season": 2, "number": None, "type": "significant_special", "airdate": "2005-12-25"},
            {"id": 2, "name": "Rose", "season": 1, "number": 1, "type": "regular", "airdate": "2005-03-26"},
        ])).add("GET", "/shows/210", resp(200, {"id": 210, "name": "Doctor Who", "externals": {"imdb": "tt0436992"}}))
        self.maze = TVMazeProvider(make_http(t, "tvmaze"))

    def episodes(self, ids, season, order, only=None, cancel=None):
        if only == [TV]:
            return {TV: LookupResult(TV, LookupStatus.FOUND, TVDB_S0)}
        return {TM: LookupResult(TM, LookupStatus.NOT_FOUND, None, "geen")}

    def provider(self, name):
        return self.maze if name is MZ else None


def test_controle_specials_commando(tmp_path):
    cases = {"cases": [{"titel": "Doctor Who", "jaar": 2005, "imdb": "tt0436992", "tvmaze": 210,
                        "specials": [{"nr": 2, "tvdb": 311603}, {"nr": 4, "tvdb": 306978}]}]}
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    # tvmaze-ID via de case meegeven: resolve() met lege providerlijst vult niets aan
    import media_tools.diagnostics.specials_check as sc
    original = sc.ProviderIds
    sc.ProviderIds = lambda imdb=None, tvdb=None: ProviderIds(imdb=imdb, tvdb=tvdb, tvmaze=210)
    try:
        out = io.StringIO()
        code = run_specials_check(StubService(), out, path)
    finally:
        sc.ProviderIds = original
    text = out.getvalue()
    assert code == 0
    assert "5 afleveringen, waarvan 2 echte specials" in text
    assert "TMDb: geen specials" in text
    assert "<== klopt precies" in text
    assert "JA      2  The Christmas Invasion" in text


def test_tvdb_levert_de_signalen():
    t = (FakeTransport()
         .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
         .add("GET", "/v4/series/78804/episodes/official", resp(200, {"status": "success", "data": {"episodes": [
             {"id": 311603, "seasonNumber": 0, "number": 2, "name": "The Christmas Invasion", "aired": "2005-12-25",
              "runtime": 60, "airsBeforeSeason": 2, "airsBeforeEpisode": 1, "airsAfterSeason": None, "isMovie": 0}]},
             "links": {"next": None}})))
    e = TVDBProvider(make_http(t, "tvdb"), api_key="k").get_episodes(ProviderIds(tvdb=78804), 0).value[0]
    assert (e.airs_before_season, e.airs_before_episode, e.airs_after_season, e.is_movie) == (2, 1, None, False)


def test_tvmaze_specials_ophalen():
    t = (FakeTransport()
         .add("GET", "/shows/169", resp(200, fixture("tvmaze/show.json")))
         .add("GET", "/shows/169/episodes", resp(200, [
             {"id": 5, "name": "Minisode", "season": 2, "number": None, "type": "insignificant_special", "airdate": "2009-02-17"},
             {"id": 6, "name": "Pilot", "season": 1, "number": 1, "type": "regular", "airdate": "2008-01-20"}])))
    specials = TVMazeProvider(make_http(t, "tvmaze")).get_specials(ProviderIds(tvmaze=169)).value
    assert [(s.title, s.special_type) for s in specials] == [("Minisode", "insignificant_special")]
    assert t.requests[-1].params == {"specials": 1}


def test_referentielijst_wordt_zelf_gecontroleerd():
    specials = [
        {"nr": 2, "titel": "The Christmas Invasion", "tvdb": 311603},          # klopt
        {"nr": 3, "titel": "The Runaway Bride", "tvdb": 306978},               # nummer wijkt af
        {"nr": 5, "titel": "Attack of the Graske", "tvdb": 902},               # ID hoort bij Time Crash
        {"nr": 9, "titel": "Doctor Who Confidential: A New Dimension", "tvdb": 1},  # ID bestaat niet
    ]
    problems = verify_reference(specials, TVDB_S0)
    assert len(problems) == 3
    assert "nummer: 'The Runaway Bride' (ID 306978) is bij TVDB S00E04, lijst zegt E03" in problems
    assert any(p.startswith("titel: ID 902 is bij TVDB 'Time Crash'") and "S00E03 met ID 901" in p for p in problems)
    assert any(p.startswith("ID 1 (") and "S00E01 met ID 900" in p for p in problems)
