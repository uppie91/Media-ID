"""Seizoensniveau: seizoen-ID's per provider, specials (seizoen 0) en de CLI."""

from __future__ import annotations

import io
import json

from media_tools.application.services.season_service import SeasonService, season_kind
from media_tools.cli import main
from media_tools.domain.models import LookupResult, LookupStatus, ProviderIds, ProviderName, SeasonOrder, SeasonRecord
from media_tools.infrastructure.config.credentials import Credentials
from tests.fakes import FakeTransport, fast_service, fixture, resp
from tests.unit.test_identification import omdb_router

KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")
IDS = ProviderIds(imdb="tt0436992", tmdb=57243, tvdb=78804)
TV, TM, OM = ProviderName.TVDB, ProviderName.TMDB, ProviderName.OMDB


def rec(p, n, sid=None, order=SeasonOrder.OFFICIAL, year=None, name=None, count=None):
    return SeasonRecord(p, n, order, sid, name, year, count)


def ok(p, *seasons):
    return LookupResult(p, LookupStatus.FOUND, tuple(seasons))


class StubQueries:
    """Geeft per volgorde vaste seizoenslijsten terug."""

    def __init__(self, by_order: dict[SeasonOrder, dict[ProviderName, LookupResult]]):
        self.by_order = by_order
        self.calls: list[tuple[SeasonOrder, object]] = []

    def seasons(self, ids, order=SeasonOrder.OFFICIAL, only=None, cancel=None):
        self.calls.append((order, only))
        results = self.by_order.get(order, {})
        return {p: r for p, r in results.items() if not only or p in only}


def doctor_who() -> StubQueries:
    return StubQueries({
        SeasonOrder.OFFICIAL: {
            TM: ok(TM, rec(TM, 0, 3627, year=2005, name="Specials", count=150), rec(TM, 1, 3624, year=2005, count=13), rec(TM, 2, 3625, year=2006, count=13)),
            OM: ok(OM, rec(OM, 1), rec(OM, 2)),
            TV: ok(TV, rec(TV, 0, 12345, year=2005), rec(TV, 1, 12346, year=2005), rec(TV, 2, 12347, year=2006)),
        },
        SeasonOrder.DVD: {TV: ok(TV, rec(TV, 1, 900, SeasonOrder.DVD), rec(TV, 1, 901, SeasonOrder.DVD), rec(TV, 7, 907, SeasonOrder.DVD))},
        SeasonOrder.ABSOLUTE: {TV: ok(TV, rec(TV, 1, 800, SeasonOrder.ABSOLUTE))},
    })


def test_seizoen_0_is_specials():
    assert season_kind(0) == "specials" and season_kind(1) == "regulier" and season_kind(12) == "regulier"


def test_regulier_seizoen_geeft_id_per_provider():
    r = SeasonService(doctor_who()).season(IDS, 1)
    assert r.status is LookupStatus.FOUND and r.kind == "regulier" and not r.ambiguous
    assert r.ids == {TM: 3624, TV: 12346}
    assert r.exists_at[OM] is True and OM not in r.ids
    assert not r.warnings


def test_specials_seizoen_0_zonder_omdb():
    r = SeasonService(doctor_who()).season(IDS, 0)
    assert r.status is LookupStatus.FOUND and r.kind == "specials"
    assert r.ids == {TM: 3627, TV: 12345}
    assert r.exists_at[OM] is None  # OMDb kent geen specials: geen 'ontbreekt'-waarschuwing
    assert not r.warnings
    assert any("geen specials" in n for n in r.notes)


def test_onbekend_seizoen_noemt_bekende_seizoenen_en_andere_volgorde():
    q = doctor_who()
    r = SeasonService(q).season(IDS, 7)
    assert r.status is LookupStatus.NOT_FOUND and not r.ids
    assert any("Bekende seizoenen: 0, 1, 2" in n for n in r.notes)
    # wel in dvd-volgorde, maar niet stilzwijgend overgenomen
    assert any("wel in: dvd" in n and "niet automatisch" in n for n in r.notes)


def test_dubbel_seizoennummer_kiest_geen_id():
    r = SeasonService(doctor_who()).season(IDS, 1, SeasonOrder.DVD)
    assert r.ambiguous and TV not in r.ids
    assert {o.provider_season_id for o in r.options} == {900, 901}
    assert any("2 keer" in w for w in r.warnings)
    # TMDb/OMDb kennen geen dvd-volgorde en tellen dan niet mee
    assert set(r.results) == {TV}


def test_ontbreekt_bij_een_provider_en_jaar_verschil():
    q = StubQueries({SeasonOrder.OFFICIAL: {
        TM: ok(TM, rec(TM, 1, 1, year=2010), rec(TM, 3, 3, year=2012)),
        TV: ok(TV, rec(TV, 1, 11, year=2014)),
    }})
    service = SeasonService(q)
    r1 = service.season(IDS, 1)
    assert any("jaar verschilt" in w for w in r1.warnings)
    r3 = service.season(IDS, 3)
    assert r3.status is LookupStatus.FOUND and r3.ids == {TM: 3}
    assert any("ontbreekt bij tvdb" in w for w in r3.warnings)


def test_provider_fout_geeft_status_door():
    q = StubQueries({SeasonOrder.OFFICIAL: {TV: LookupResult(TV, LookupStatus.UNAVAILABLE, None, "time-out")}})
    r = SeasonService(q).season(IDS, 1)
    assert r.status is LookupStatus.UNAVAILABLE and r.exists_at[TV] is None


def test_negatief_seizoen_is_ongeldig():
    assert SeasonService(doctor_who()).season(IDS, -1).status is LookupStatus.INVALID_INPUT


def test_overzicht_per_seizoennummer():
    o = SeasonService(doctor_who()).overview(IDS)
    assert [r.number for r in o.rows] == [0, 1, 2]
    assert [r.kind for r in o.rows] == ["specials", "regulier", "regulier"]
    assert o.rows[0].missing_at([TM, TV]) == []
    assert o.rows[0].by_provider[OM] == ()


def test_overzicht_dvd_meldt_dubbele_nummers():
    o = SeasonService(doctor_who()).overview(IDS, SeasonOrder.DVD)
    assert any("seizoen 1 komt 2 keer" in w for w in o.warnings)


# --- CLI, end-to-end met nep-HTTP (Breaking Bad) ---------------------------------

def breaking_bad() -> FakeTransport:
    return (FakeTransport()
            .add("GET", "/3/search/tv", resp(200, fixture("tmdb/search_tv.json")))
            .add("GET", "/3/tv/1396", resp(200, fixture("tmdb/tv.json")))
            .add("GET", "/3/find/tt0903747", resp(200, {"tv_results": [{"id": 1396}], "movie_results": []}))
            .add("GET", "/", omdb_router({"tt0903747": fixture("omdb/series.json")}, {}))
            .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
            .add("GET", "/v4/search", resp(200, fixture("tvdb/search_series.json")))
            .add("GET", "/v4/search/remoteid/tt0903747", resp(200, fixture("tvdb/remoteid.json")))
            .add("GET", "/v4/series/81189/extended", resp(200, fixture("tvdb/series_extended.json"))))


def run(argv):
    out = io.StringIO()
    code = main(argv, service=fast_service(KEYS, breaking_bad()), out=out)
    return code, out.getvalue()


def test_cli_serie_met_seizoen():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--seizoen", "1"])
    assert code == 0
    assert "Serie:    Breaking Bad (2008)" in out
    assert "Seizoen:  1  [volgorde official]" in out
    assert "[TVDB]  seizoen-id 30273" in out
    assert "[TMDB]  seizoen-id 3577" in out
    assert "[OMDB]  seizoen bestaat" in out


def test_cli_specials():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--seizoen", "0"])
    assert code == 0
    assert "Seizoen:  0 (specials)" in out
    assert "seizoen-id 30272" in out and "seizoen-id 3572" in out
    assert "[OMDB]  n.v.t. (geen specials)" in out


def test_cli_seizoen_op_id_en_json():
    code, out = run(["query", "serie", "--imdb", "tt0903747", "--seizoen", "2", "--json"])
    assert code == 0
    data = json.loads(out)
    assert data["serie"] == "Breaking Bad (2008)"
    assert data["seizoen"]["ids"] == {"tmdb": 3573, "tvdb": 30274}
    assert data["seizoen"]["kind"] == "regulier"


def test_cli_dvd_volgorde_dubbel_seizoen():
    code, out = run(["query", "serie", "--tvdb", "81189", "--seizoen", "1", "--volgorde", "dvd"])
    assert code == 1
    assert "niet eenduidig: id 50001, id 50002" in out


def test_cli_seizoenenoverzicht():
    code, out = run(["query", "serie", "Breaking Bad", "--jaar", "2008", "--seizoenen"])
    assert code == 0
    lines = out.splitlines()
    assert any(line.split()[:4] == ["0", "specials", "30272", "3572"] for line in lines)
    assert any(line.split()[:4] == ["1", "regulier", "30273", "3577"] for line in lines)
    # OMDb noemt 5 seizoenen, de fixtures van TVDB/TMDb maar 2: zichtbaar gemaakt
    assert "seizoen 3 ontbreekt bij" in out
    assert "reguliere seizoenen + specials (seizoen 0)" in out


def test_cli_seizoen_bij_film_is_fout():
    out = io.StringIO()
    assert main(["query", "film", "Dune", "--seizoen", "1"], service=fast_service(KEYS, FakeTransport()), out=out) == 2
