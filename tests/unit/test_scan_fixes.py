"""Fixes na de volledige scan van de seriebibliotheek (12-12-2026)."""

from __future__ import annotations

import pytest

from media_tools.application.services import episode_files
from media_tools.application.services.episode_files import (
    base_title,
    check_episode_files,
    coverage,
)
from media_tools.application.services.episode_service import EpisodeLine
from media_tools.application.services.folder_identification import (
    ScanStatus,
    scan_units,
)
from media_tools.application.services.season_folders import match_season_folders
from media_tools.domain.episode_names import parse_episode_filename
from media_tools.domain.folder_names import (
    ScannedFolder,
    parse_folder_name,
    season_number_from_folder,
)
from media_tools.domain.models import (
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    MediaKind,
    SeasonOrder,
)
from media_tools.infrastructure.filesystem.folder_scanner import scan_media
from tests.unit.test_folder_scan import make_tree
from tests.unit.test_seasons import IDS, TV, ok, rec

TODAY = "2026-12-12"


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(episode_files, "_today", lambda: TODAY)
    import media_tools.application.services.season_folders as sf
    monkeypatch.setattr(sf, "_today", lambda: TODAY)


# --- A1: getal in de titel -----------------------------------------------------------------

@pytest.mark.parametrize("name, episodes, title", [
    ("Castle - S04E21 - 47 Seconds - (2009) - {imdb-tt1219024}.mkv", (21,), "47 Seconds"),
    ("Mr. Robot - S04E01 - 401 Unauthorized.mkv", (1,), "401 Unauthorized"),
    ("MASH - S02E02 - 5 O'Clock Charlie - (1973) - {imdb-tt0068098} - {tvdbep-29699}.mkv", (2,), "5 O'Clock Charlie"),
    ("Doctor Who - S01E04 - 73 Yards.mkv", (4,), "73 Yards"),
    ("Show - 1x21 - 47 Seconds.mkv", (21,), "47 Seconds"),
    ("Show - S01E01-02 - Pilot.mkv", (1, 2), "Pilot"),
    ("Show - S01E01E02.mkv", (1, 2), None),
    ("Show.S01E01-E02.mkv", (1, 2), None),
    ("Show S01E01-S01E02.mkv", (1, 2), None),
    ("Show - 1x01-02 - X.mkv", (1, 2), "X"),
])
def test_getal_in_titel_is_geen_aflevering(name, episodes, title):
    parsed = parse_episode_filename(name)
    assert parsed.episodes == episodes and parsed.title == title


# --- A2 en B9: seizoennummer uit mapnaam ------------------------------------------------------

@pytest.mark.parametrize("name, number", [
    ("Special Ops Lioness - 2023 - Seizoen 1", 1),
    ("Special Ops Lioness - 2023 - Seizoen 2", 2),
    ("Mobland Seisoen2 afl. 01 tot en met 08", 2),
    ("Specials", 0),
    ("Special Ops Lioness Specials", 0),
    ("The Pretender Movies", None),
])
def test_seizoennummer_gaat_voor_specials(name, number):
    assert season_number_from_folder(name) == number


def test_submap_zonder_seizoennummer_hoort_bij_de_serie(tmp_path):
    make_tree(tmp_path,
              "The Pretender (1996)/The Pretender Season 01 (1996)/S01E01.mkv",
              "The Pretender (1996)/The Pretender Movies/Island of the Haunted.mkv",
              "MobLand (2025)/MobLand Season 01 (2025)/S01E01.mkv",
              "MobLand (2025)/Mobland Seisoen2 afl. 01 tot en met 08/S02E01.mkv")
    units = scan_units(list(scan_media(str(tmp_path))), MediaKind.SERIES)
    assert [(u.folder.relative, u.note, len(u.seasons)) for u in units] == [
        ("MobLand (2025)", "2 seizoenen", 2),
        ("The Pretender (1996)", "1 seizoen", 2),
    ]


# --- B5, B6, B7: dekking ----------------------------------------------------------------------

def test_basistitel_zonder_deelaanduiding():
    assert base_title("Awakening (2)") == base_title("Awakening, Part 1") == base_title("Awakening Part Two") == "awakening"
    assert base_title("Daybreak (3)") == "daybreak" and base_title(None) == ""


def test_dubbele_aflevering_in_een_bestand_is_geen_ontbrekende():
    titles = {1: "Awakening (1)", 2: "Awakening (2)", 3: "Planet", 4: "Time of the Hawk (1)", 5: "Time of the Hawk (2)", 6: "X"}
    cov = coverage(("S01E01 - Awakening.mkv", "S01E03 - Planet.mkv", "S01E04 - Time of the Hawk.mkv"), 1, (1, 2, 3, 4, 5, 6), titles)
    assert cov.in_one_file == ((1, 2), (4, 5)) and cov.missing == (6,)
    assert "waarschijnlijk dubbel in 1 bestand: E01+E02, E04+E05" in cov.summary()
    # een ontbrekende aflevering met een andere titel blijft ontbreken
    assert coverage(("S01E03 - Planet.mkv",), 1, (3, 4), {3: "Planet", 4: "Vegas"}).missing == (4,)


def test_delen_van_een_aflevering_zijn_geen_dubbel():
    cov = coverage(("S06E01 - Broken (1).mkv", "S06E01 - Broken (2).mkv", "S06E02 - X.mkv", "S06E02 - X kopie.mkv"), 6, (1, 2))
    assert cov.in_parts == {1: 2} and cov.duplicates == {2: 2}


def test_nog_niet_uitgezonden_afleveringen():
    cov = coverage(("S03E01.mkv",), 3, (1, 2, 3), aired={1: "2025-01-01", 2: "2026-12-01", 3: "2027-01-05"})
    assert cov.missing == (2,) and cov.not_aired == (3,) and "nog niet uitgezonden: E03" in cov.summary()


def test_special_in_seizoensmap_telt_niet_als_onbekend():
    cov = coverage(("S10E00 - Christmas Special.mkv", "S10E01.mkv"), 10, (1,))
    assert cov.complete and cov.specials_here == ("S10E00 - Christmas Special.mkv",)


def test_extras_in_seizoen_0_zijn_bekend():
    cov = coverage(("S00E01.mkv", "S00E05.mkv"), 0, (1, 2), known_extra=(5, 6))
    assert cov.extra == () and cov.known_extras == (5,) and cov.missing == (2,)


def line(n, title, aired=None):
    return EpisodeLine(n, title, None, aired, {"tvdb": 1000 + n}, {})


def test_bestandscontrole_special_en_delen():
    lines = (line(1, "Broken"), line(2, "Epic Fail"))
    files = [(n, f"/m/{n}") for n in ("House - S06E01 - Broken (1).mkv", "House - S06E01 - Broken (2).mkv", "House - S06E00 - Xmas.mkv")]
    results, cov = check_episode_files(files, [], 6, lines, None)
    by_name = {r.name: r for r in results}
    assert "ook in" not in by_name["House - S06E01 - Broken (1).mkv"].remark
    special = by_name["House - S06E00 - Xmas.mkv"]
    assert special.status is ScanStatus.CHECK and "hoort bij seizoen 0" in special.remark
    assert cov.in_parts == {1: 2} and cov.missing == (2,)


def test_bestandscontrole_alleen_extras_bij_specials():
    extras = (line(1, "Jetsons Christmas"), line(2, "Jetsons Meet the Flintstones"))
    results, cov = check_episode_files([("S00E02 - Jetsons Meet the Flintstones.mkv", "/m/a")], [], 0, (), None, extras=extras)
    assert results[0].status is ScanStatus.OK and cov.missing == (1,)


# --- A3, A4, B7, B8, B9: seizoensmappen ------------------------------------------------------

class Stub:
    def __init__(self, seasons_by_order, episodes):
        self.by_order = seasons_by_order
        self.eps = episodes

    def seasons(self, ids, order=SeasonOrder.OFFICIAL, only=None, cancel=None):
        results = self.by_order.get(order, {})
        return {p: r for p, r in results.items() if not only or p in only}

    def episodes(self, ids, season, order=SeasonOrder.OFFICIAL, only=None, cancel=None):
        eps = self.eps.get(season)
        if eps is None:
            return {TV: LookupResult(TV, LookupStatus.NOT_FOUND, None, "geen")}
        return {TV: LookupResult(TV, LookupStatus.FOUND, eps)}

    def provider(self, name):
        return None


def ep(season, n, title, aired=None, runtime=None):
    return EpisodeRecord(TV, season, n, title, aired, runtime_minutes=runtime)


def folder(name, *videos):
    return ScannedFolder(f"/x/S/{name}", name, f"S/{name}", parse_folder_name(name), videos=len(videos), video_names=videos)


def stub(extra_seasons=(), episodes=None, dvd=()):
    seasons = (rec(TV, 0, 100, year=1985), rec(TV, 1, 101, year=2020), rec(TV, 2, 102, year=2021), *extra_seasons)
    return Stub({SeasonOrder.OFFICIAL: {TV: ok(TV, *seasons)}, SeasonOrder.DVD: {TV: ok(TV, *dvd)}}, episodes or {})


def test_seizoen_dat_nog_niet_is_uitgezonden():
    eps = {1: (ep(1, 1, "A", "2020-01-01"),), 2: (ep(2, 1, "B", "2021-01-01"),),
           3: (ep(3, 1, "C", "2027-02-01"),), 4: (), 5: (ep(5, 1, "E", "2026-03-01"),)}
    s = stub((rec(TV, 3, 103), rec(TV, 4, 104), rec(TV, 5, 105, year=2026), rec(TV, 6, 106, year=2027)), eps)
    res = {r.number: r for r in match_season_folders(s, IDS, (folder("Season 01", "S01E01.mkv"),))}
    assert res[2].status is ScanStatus.MISSING and res[5].status is ScanStatus.MISSING
    assert res[3].status is ScanStatus.NOT_AIRED and "2027-02-01" in res[3].remark
    assert res[4].status is ScanStatus.NOT_AIRED and res[6].status is ScanStatus.NOT_AIRED


def test_specials_filter_laat_niets_over_dan_telt_alles(monkeypatch):
    from media_tools.application.services import season_folders as sf

    class Found:
        status = LookupStatus.NOT_FOUND
        lines = ()
        extras = (line(1, "Christmas"), line(2, "Meet the Flintstones"), line(3, "Rockin' with Judy"))

    class FakeEpisodeService:
        def __init__(self, queries):
            pass

        def episodes(self, season, cancel=None):
            return Found()

    monkeypatch.setattr(sf, "EpisodeService", FakeEpisodeService)
    s = stub(episodes={1: (ep(1, 1, "A"),), 2: (ep(2, 1, "B"),)})
    names = ("The Jetsons - S00E01 - Christmas.mkv", "The Jetsons - S00E02 - Meet the Flintstones.mkv")
    r = next(x for x in match_season_folders(s, IDS, (folder("Season 00", *names),)) if x.number == 0)
    assert r.episodes == 3 and "ontbreekt: E03" in r.remark and "onbekend" not in r.remark
    assert "specials-filter niet toegepast" in r.remark


def test_special_in_seizoensmap_wordt_gekoppeld():
    eps = {1: (ep(1, 1, "A"), ep(1, 2, "B")), 0: (ep(0, 7, "Christmas Special", "2020-12-25"),)}
    s = stub(episodes=eps)
    names = ("S01E01 - A.mkv", "S01E02 - B.mkv", "S01E00 - Christmas Special.mkv")
    r = next(x for x in match_season_folders(s, IDS, (folder("Season 01", *names), folder("Season 02"))) if x.number == 1)
    assert r.status is ScanStatus.OK and "'Christmas Special' = S00E07" in r.remark


def test_tvdbs_uit_andere_volgorde_wordt_benoemd():
    s = stub(episodes={1: (ep(1, 1, "A"),)}, dvd=(rec(TV, 1, 555, SeasonOrder.DVD),))
    r = next(x for x in match_season_folders(s, IDS, (folder("Show Season 01 {tvdbs-555}", "S01E01.mkv"),)) if x.number == 1)
    assert r.status is ScanStatus.MISMATCH and "555 is seizoen 1 in volgorde 'dvd'" in r.remark


def test_miniserie_zonder_seizoensmap_is_seizoen_1():
    mini = Stub({SeasonOrder.OFFICIAL: {TV: ok(TV, rec(TV, 1, 201, year=2000))}},
                {1: (ep(1, 1, "A"), ep(1, 2, "B"), ep(1, 3, "C"))})
    serie = folder("Dune (2000)", "Dune - S01E01.mkv", "Dune - S01E02.mkv", "Dune - S01E03.mkv")
    (r,) = match_season_folders(mini, IDS, (), series_folder=serie)
    assert r.number == 1 and r.status is ScanStatus.OK and "als seizoen 1 behandeld" in r.remark
    (r,) = match_season_folders(stub(), IDS, (), series_folder=serie)
    assert r.status is ScanStatus.CHECK and "geen seizoensmappen" in r.remark
