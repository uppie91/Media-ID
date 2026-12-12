"""Mappen scannen (alleen-lezen) en per filmmap de ID's zoeken. Alles offline met tijdelijke mappen."""

from __future__ import annotations

import io
import json
import os

import pytest

from media_tools.application.services.folder_identification import ScanStatus, check_ranges, identify_folder, scan_units
from media_tools.application.services.identification_service import Identification
from media_tools.cli import main
from media_tools.domain.folder_names import FolderRole, ScannedFolder, parse_folder_name
from media_tools.domain.models import Candidate, LookupResult, LookupStatus, MediaKind, ProviderIds, ProviderName
from media_tools.infrastructure.config.app_config import AppConfig, ConfigError, load_app_config, write_config_template
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.filesystem.folder_scanner import Entry, scan_media
from tests.fakes import FakeTransport, fast_service
from tests.unit.test_identification import asterix_transport

KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")


# --- mapnamen ---------------------------------------------------------------

@pytest.mark.parametrize("name, title, year", [
    ("The Matrix (1999)", "The Matrix", 1999),
    ("The Matrix - (1999) - {imdb-tt0133093}", "The Matrix", 1999),
    ("The Matrix (1999) [imdbid-tt0133093] [tmdbid-603]", "The Matrix", 1999),
    ("The.Matrix.1999.1080p.BluRay.x264", "The Matrix", 1999),
    ("Avatar (2009) 3D HSBS", "Avatar", 2009),
    ("Avatar 3D (2009)", "Avatar", 2009),
    ("1917 (2019)", "1917", 2019),
    ("1917", "1917", None),
    ("2001 A Space Odyssey (1968)", "2001 A Space Odyssey", 1968),
    ("Blade Runner 2049 (2017)", "Blade Runner 2049", 2017),
    ("Amélie [2001]", "Amélie", 2001),
    ("Back to the Future Part II 1989", "Back to the Future Part II", 1989),
    ("Movies A-D", "Movies A-D", None),
])
def test_titel_en_jaar_uit_mapnaam(name, title, year):
    parsed = parse_folder_name(name)
    assert (parsed.title, parsed.year) == (title, year)


def test_ids_en_tags_uit_mapnaam():
    parsed = parse_folder_name("The Matrix (1999) [imdbid-tt0133093] [tmdbid-603] {tvdb-169}")
    assert parsed.ids == ProviderIds(imdb="tt0133093", tmdb=603, tvdb=169)
    assert parse_folder_name("Avatar (2009) 3D HSBS").tags == ("3D", "HSBS")


# --- scannen ----------------------------------------------------------------

def make_tree(root, *paths):
    """Paden die op een extensie eindigen worden (lege) bestanden, de rest mappen."""
    for p in paths:
        full = os.path.join(root, *p.split("/"))
        if os.path.splitext(p)[1] and not p.endswith(")"):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()
        else:
            os.makedirs(full, exist_ok=True)


def roles(found):
    return [(f.relative.replace(os.sep, "/"), f.role.value) for f in found]


def test_scan_daalt_af_tot_mappen_met_video(tmp_path):
    make_tree(tmp_path,
              "Action (1983 - 2026)/Die Hard (1988)/Die Hard (1988).mkv",
              "Action (1983 - 2026)/Die Hard (1988)/Subs/nl.srt",
              "Music (1973 - 1998)/Mamma Mia (2008 - 2018)/Mamma Mia! (2008)/film.mkv",
              "Music (1973 - 1998)/Mamma Mia (2008 - 2018)/Mamma Mia! Here We Go Again (2018)/film.mp4",
              "Music (1973 - 1998)/Still Crazy (1998)/BDMV",
              "Music (1973 - 1998)/Losse Film (1990).avi",
              "Music (1973 - 1998)/Alleen ondertitels (2000)/x.srt",
              "Drama (1962 - 2025)/Leeg/Ook leeg",
              ".hidden (2000)/a.mkv", "@eaDir/a.mkv", "#recycle", "System Volume Information",
              "Los in root (2001).mkv", "notities.txt")
    found = list(scan_media(str(tmp_path)))
    assert roles(found) == [
        ("Action (1983 - 2026)/Die Hard (1988)", "media"),
        ("Action (1983 - 2026)", "groep"),
        ("Drama (1962 - 2025)", "leeg"),
        ("Los in root (2001).mkv", "bestand"),
        ("Music (1973 - 1998)/Alleen ondertitels (2000)", "leeg"),
        ("Music (1973 - 1998)/Losse Film (1990).avi", "bestand"),
        ("Music (1973 - 1998)/Mamma Mia (2008 - 2018)/Mamma Mia! (2008)", "media"),
        ("Music (1973 - 1998)/Mamma Mia (2008 - 2018)/Mamma Mia! Here We Go Again (2018)", "media"),
        ("Music (1973 - 1998)/Mamma Mia (2008 - 2018)", "groep"),
        ("Music (1973 - 1998)/Still Crazy (1998)", "media"),
        ("Music (1973 - 1998)", "groep"),
    ]
    losse = next(f for f in found if f.name == "Losse Film (1990).avi")
    assert (losse.parsed.title, losse.parsed.year) == ("Losse Film", 1990)


def test_map_met_jaarbereik_is_altijd_een_groep(tmp_path):
    make_tree(tmp_path, "Mamma Mia (2008 - 2018)/los.mkv", "Mamma Mia (2008 - 2018)/Mamma Mia! (2008)/film.mkv")
    assert roles(scan_media(str(tmp_path))) == [
        ("Mamma Mia (2008 - 2018)/los.mkv", "bestand"),
        ("Mamma Mia (2008 - 2018)/Mamma Mia! (2008)", "media"),
        ("Mamma Mia (2008 - 2018)", "groep"),
    ]


def test_jaarbereik_is_geen_filmjaar():
    parsed = parse_folder_name("Action (1983 - 2026)")
    assert (parsed.title, parsed.year, parsed.year_range) == ("Action", None, (1983, 2026))


def test_scan_respecteert_diepte(tmp_path):
    make_tree(tmp_path, "A/B/C (2000)/film.mkv")
    assert roles(scan_media(str(tmp_path), max_depth=2))[0] == ("A/B", "fout")
    assert roles(scan_media(str(tmp_path), max_depth=3))[0] == ("A/B/C (2000)", "media")


def test_scan_wijzigt_niets(tmp_path):
    make_tree(tmp_path, "Action (1983 - 2026)/Die Hard (1988)/film.mkv", "Action (1983 - 2026)/Die Hard (1988)/Subs/nl.srt")
    before = sorted((d, tuple(sorted(f)), tuple(sorted(s))) for d, f, s in os.walk(tmp_path))
    mtimes = {p: os.stat(p).st_mtime_ns for p, _, _ in os.walk(tmp_path)}
    list(scan_media(str(tmp_path)))
    assert sorted((d, tuple(sorted(f)), tuple(sorted(s))) for d, f, s in os.walk(tmp_path)) == before
    assert {p: os.stat(p).st_mtime_ns for p, _, _ in os.walk(tmp_path)} == mtimes


def test_onbereikbaar_pad_geeft_foutregel(tmp_path):
    found = list(scan_media(str(tmp_path / "bestaat-niet")))
    assert len(found) == 1 and found[0].error == "pad bestaat niet of is niet bereikbaar"


def test_onleesbare_submap_geeft_foutregel():
    def listdir(path):
        if path == "root":
            return [Entry("Geheim", "root/Geheim", True), Entry("Up (2009)", "root/Up (2009)", True)]
        if path == "root/Up (2009)":
            return [Entry("up.mkv", "root/Up (2009)/up.mkv", False)]
        raise PermissionError(13, "denied")
    found = list(scan_media("root", listdir=listdir))
    assert [(f.name, f.role.value, f.error) for f in found] == [("Geheim", "fout", "geen toegang"), ("Up (2009)", "media", None)]


def test_series_seizoensmappen_horen_bij_de_serie(tmp_path):
    make_tree(tmp_path,
              "Drama (2000 - 2010)/Breaking Bad (2008)/Season 01/e1.mkv", "Drama (2000 - 2010)/Breaking Bad (2008)/Season 02/e1.mkv",
              "Drama (2000 - 2010)/Breaking Bad (2008)/Specials/s1.mkv", "Drama (2000 - 2010)/Breaking Bad (2008)/Extras/x.mkv",
              "Doctor Who (2005)/Series 1/e1.mkv",
              "Fawlty Towers/e1.mkv",
              "Drama (2000 - 2010)/los S01E01.mkv")
    units = scan_units(list(scan_media(str(tmp_path))), MediaKind.SERIES)
    assert [(u.folder.relative.replace(os.sep, "/"), u.note, u.identify) for u in units] == [
        ("Doctor Who (2005)", "1 seizoen", True),
        ("Drama (2000 - 2010)/Breaking Bad (2008)", "3 seizoenen", True),
        ("Drama (2000 - 2010)/los S01E01.mkv", "los bestand", False),
        ("Fawlty Towers", "", True),
    ]
    assert units[1].folder.parsed.title == "Breaking Bad" and units[1].folder.videos == 4


def test_controle_jaarbereik(tmp_path):
    make_tree(tmp_path,
              "Action (1983 - 2026)/Die Hard (1988)/f.mkv", "Action (1983 - 2026)/Dune (2021)/f.mkv",
              "Music (1973 - 1998)/Jesus Christ Superstar (1973)/f.mkv", "Music (1973 - 1998)/Still Crazy (1998)/f.mkv",
              "Music (1973 - 1998)/Zonder jaar/f.mkv")
    entries = list(scan_media(str(tmp_path)))
    checks = check_ranges(entries, scan_units(entries, MediaKind.MOVIE))
    assert [(c.folder.name, c.expected, c.actual, c.count, c.without_year, c.ok) for c in checks] == [
        ("Action (1983 - 2026)", (1983, 2026), (1988, 2021), 2, 0, False),
        ("Music (1973 - 1998)", (1973, 1998), (1973, 1998), 3, 1, True),
    ]


# --- identificatie per map ----------------------------------------------------

class StubIdent:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def identify(self, kind, title, year, cancel=None, min_year=None):
        self.calls.append((kind, title, year))
        self.min_year = min_year
        return self.result(title, year) if callable(self.result) else self.result

    def identify_by_spelling(self, kind, title, year, cancel=None, min_year=None):
        return None


def ident_result(title="The Matrix", year=1999, ids=ProviderIds(imdb="tt0133093", tmdb=603), options=(), warnings=(), searches=None):
    chosen = Candidate(ProviderName.TMDB, MediaKind.MOVIE, title, year, ids) if title else None
    searches = searches if searches is not None else {ProviderName.TMDB: LookupResult(ProviderName.TMDB, LookupStatus.FOUND, ())}
    return Identification(MediaKind.MOVIE, title or "x", year, LookupStatus.FOUND if chosen else LookupStatus.NOT_FOUND,
                          ids if chosen else ProviderIds(), chosen, options, searches, {}, (), warnings)


def folder(name):
    return ScannedFolder(name, name, name, parse_folder_name(name))


def test_identificatie_gebruikt_titel_en_jaar_niet_de_ids_uit_de_map():
    stub = StubIdent(ident_result())
    r = identify_folder(stub, folder("The Matrix (1999) {imdb-tt0133093}"))
    assert stub.calls == [(MediaKind.MOVIE, "The Matrix", 1999)]
    assert r.status is ScanStatus.OK and r.ids.tmdb == 603 and "kloppen" in r.remark


def test_afwijkend_id_in_mapnaam():
    r = identify_folder(StubIdent(ident_result()), folder("The Matrix (1999) {imdb-tt9999999}"))
    assert r.status is ScanStatus.MISMATCH and "tt9999999" in r.remark


def test_afwijkend_jaar_en_waarschuwing_geven_let_op():
    assert identify_folder(StubIdent(ident_result(year=2000)), folder("The Matrix (1999)")).status is ScanStatus.CHECK
    assert identify_folder(StubIdent(ident_result(warnings=("x",))), folder("The Matrix (1999)")).status is ScanStatus.CHECK
    assert identify_folder(StubIdent(ident_result()), folder("The Matrix")).status is ScanStatus.CHECK


def test_keuze_niet_gevonden_en_fout():
    two = (Candidate(ProviderName.TMDB, MediaKind.MOVIE, "Dune", 1984, ProviderIds(tmdb=1)),
           Candidate(ProviderName.TMDB, MediaKind.MOVIE, "Dune", 2021, ProviderIds(tmdb=2)))
    r = identify_folder(StubIdent(ident_result(title=None, options=two)), folder("Dune"))
    assert r.status is ScanStatus.CHOICE and r.remark.startswith("2 kandidaten")
    one = identify_folder(StubIdent(ident_result(title=None, options=two[:1])), folder("Dune"))
    assert one.remark.startswith("1 kandidaat;")
    assert identify_folder(StubIdent(ident_result(title=None)), folder("Onbekend (2001)")).status is ScanStatus.NOT_FOUND
    down = {ProviderName.TMDB: LookupResult(ProviderName.TMDB, LookupStatus.UNAVAILABLE)}
    r = identify_folder(StubIdent(ident_result(title=None, searches=down)), folder("Up (2009)"))
    assert r.status is ScanStatus.ERROR and "unavailable" in r.remark
    unreadable = ScannedFolder("p", "p", "p", error="geen toegang")
    assert identify_folder(StubIdent(None), unreadable).status is ScanStatus.ERROR


# --- config.json --------------------------------------------------------------

def test_config_paden_laden(tmp_path):
    path = tmp_path / "config.json"
    assert load_app_config(path) == AppConfig()
    assert write_config_template(path) and not write_config_template(path)
    path.write_text(json.dumps({"media": {"films": "\\\\RASNAS\\Films-on-RasNas12", "3d": ["\\\\RASNAS\\3D-on-RasNas12", ""]}}))
    config = load_app_config(path)
    assert config.paths("films") == ("\\\\RASNAS\\Films-on-RasNas12",)
    assert config.paths("3d") == ("\\\\RASNAS\\3D-on-RasNas12",)
    assert config.paths("series") == ()


def test_config_enkele_backslash_geeft_duidelijke_fout(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"media": {"films": ["\\RASNAS\\Films"]}}')
    with pytest.raises(ConfigError, match="dubbel"):
        load_app_config(path)


# --- CLI ----------------------------------------------------------------------

@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_ID_CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setenv("MEDIA_ID_SECRETS_FILE", str(tmp_path / "secrets.json"))
    return tmp_path


def run(argv, transport=None):
    out = io.StringIO()
    code = main(argv, service=fast_service(KEYS, transport or asterix_transport()), out=out)
    return code, out.getvalue()


def test_cli_scan_films_uit_config(cli_env):
    films = cli_env / "Films"
    make_tree(films, "Avontuur (1960 - 1970)/Asterix and Cleopatra (1968)/film.mkv", "Avontuur (1960 - 1970)/Asterix and Cleopatra (1968)/Subs")
    (cli_env / "config.json").write_text(json.dumps({"media": {"films": [str(films)]}}))
    code, out = run(["scan", "films", "--csv", str(cli_env / "uit.csv")])
    assert code == 0
    line = next(l for l in out.splitlines() if l.startswith(os.path.join("Avontuur (1960 - 1970)", "Asterix and Cleopatra (1968)")))
    assert "Asterix and Cleopatra" in line and "1968" in line and "tt0062687" in line and "9929" in line and "OK" in line
    assert "Films: 1 (alleen namen gelezen" in out
    assert "Jaarbereik" in out and "1960 - 1970  1968 - 1968" in out and "WIJKT AF" in out
    csv_text = (cli_env / "uit.csv").read_text(encoding="utf-8-sig")
    assert csv_text.splitlines()[0].startswith("Scanpad;Map;Gevonden titel;Jaar;IMDb")
    assert "tt0062687" in csv_text
    assert sorted(os.listdir(films / "Avontuur (1960 - 1970)" / "Asterix and Cleopatra (1968)")) == ["Subs", "film.mkv"]


def test_cli_scan_max_en_json(cli_env):
    make_tree(cli_env / "F", "Asterix and Cleopatra (1968)/a.mkv", "Zzz Onbekend (1950)/b.mkv")
    code, out = run(["scan", "films", "--pad", str(cli_env / "F"), "--max", "1", "--json"])
    data = json.loads(out)["resultaten"]
    assert code == 0 and len(data) == 1 and data[0]["imdb"] == "tt0062687" and data[0]["jaar_uit_naam"] == 1968


def test_cli_scan_zonder_paden_geeft_uitleg(cli_env, capsys):
    code, _ = run(["scan", "films"], FakeTransport())
    assert code == 2 and "config init" in capsys.readouterr().err


def test_cli_config_init_maakt_beide_bestanden(cli_env):
    code, out = run(["config", "init"], FakeTransport())
    assert code == 0 and (cli_env / "config.json").exists() and (cli_env / "secrets.json").exists()
    code, out = run(["config", "toon"], FakeTransport())
    assert "Mediapaden" in out and "films" in out


# --- verbeteringen na de eerste echte scan (3D-map) ---------------------------------

from media_tools.application.services.identification_service import IdentificationService
from media_tools.domain.titles import titles_match
from media_tools.infrastructure.http import HttpRequest
from tests.fakes import resp

TMDB_ONLY = Credentials(tmdb_token="t")


def tmdb_transport(by_query):
    """TMDb-zoekresultaten per zoekterm; details geven dezelfde titel terug."""
    everything = {r["id"]: r for rs in by_query.values() for r in rs}

    def search(request: HttpRequest):
        return resp(200, {"results": by_query.get(request.params.get("query"), [])})

    def detail(request: HttpRequest):
        hit = everything[int(request.url.rsplit("/", 1)[1])]
        return resp(200, {"id": hit["id"], "title": hit["title"], "release_date": hit["release_date"], "imdb_id": None})

    t = FakeTransport().add("GET", "/3/search/movie", search)
    for tmdb in everything:
        t.add("GET", f"/3/movie/{tmdb}", detail)
    return t


def scan_one(name, by_query, three_d=False):
    ident = IdentificationService(fast_service(TMDB_ONLY, tmdb_transport(by_query)))
    return identify_folder(ident, folder(name), three_d=three_d)


def test_episode_aanduiding_telt_niet_mee_in_de_titel():
    assert titles_match("Star Wars: The Force Awakens", "Star Wars Episode VII - The Force Awakens")
    assert titles_match("Star Wars: Episode I - The Phantom Menace", "Star Wars The Phantom Menace")
    assert not titles_match("Star Wars: The Last Jedi", "Star Wars Episode VII - The Force Awakens")


def test_star_wars_episode_wordt_gevonden():
    r = scan_one("Star Wars Episode VII - The Force Awakens 3D",
                 {"Star Wars Episode VII - The Force Awakens": [{"id": 140607, "title": "Star Wars: The Force Awakens", "release_date": "2015-12-15"}]})
    assert r.title == "Star Wars: The Force Awakens" and r.year == 2015 and r.ids.tmdb == 140607
    assert r.status is ScanStatus.CHECK  # alleen omdat het jaartal in de mapnaam ontbreekt


HOBBIT = [
    {"id": 1362, "title": "The Hobbit", "release_date": "1977-11-27"},
    {"id": 49051, "title": "The Hobbit: An Unexpected Journey", "release_date": "2012-12-12"},
    {"id": 57158, "title": "The Hobbit: The Desolation of Smaug", "release_date": "2013-12-11"},
    {"id": 122917, "title": "The Hobbit: The Battle of the Five Armies", "release_date": "2014-12-10"},
]


def test_3d_zonder_jaartal_kiest_niet_de_oude_tekenfilm():
    r = scan_one("The Hobbit 3D", {"The Hobbit": HOBBIT})
    assert r.status is ScanStatus.CHOICE and r.title is None
    assert {c.ids.tmdb for c in r.identification.options} == {49051, 57158, 122917}


def test_zonder_3d_blijft_de_gewone_keuze():
    r = scan_one("The Hobbit", {"The Hobbit": HOBBIT})
    assert r.ids.tmdb == 1362


def test_3d_valt_terug_op_oude_film_als_er_geen_recente_past():
    r = scan_one("Dial M for Murder 3D", {"Dial M for Murder": [{"id": 521, "title": "Dial M for Murder", "release_date": "1954-05-29"},
                                                                 {"id": 9, "title": "Iets anders", "release_date": "2015-01-01"}]})
    assert r.ids.tmdb == 521


def test_3d_map_zonder_3d_in_de_naam_gebruikt_ook_de_jaargrens():
    assert scan_one("The Hobbit", {"The Hobbit": HOBBIT}, three_d=True).status is ScanStatus.CHOICE


HOTEL = [
    {"id": 76492, "title": "Hotel Transylvania", "release_date": "2012-09-20"},
    {"id": 159824, "title": "Hotel Transylvania 2", "release_date": "2015-09-21"},
    {"id": 400155, "title": "Hotel Transylvania 3: Summer Vacation", "release_date": "2018-06-28"},
    {"id": 11, "title": "Grand Budapest Hotel", "release_date": "2014-02-26"},
]


def test_spellingsvariant_wordt_gevonden_met_let_op():
    r = scan_one("Hotel Transsylvania", {"Hotel": HOTEL})
    assert r.ids.tmdb == 76492 and r.status is ScanStatus.CHECK
    assert "spelling wijkt af" in r.remark


def test_spellingsvariant_niet_bij_twijfel_of_ander_jaar():
    assert scan_one("Hotel Transsylvania (2015)", {"Hotel": HOTEL}).status is ScanStatus.NOT_FOUND
    twins = HOTEL + [{"id": 99, "title": "Hotel Transylvania", "release_date": "2030-01-01"}]
    assert scan_one("Hotel Transsylvania", {"Hotel": twins}).status is ScanStatus.NOT_FOUND
    assert scan_one("Hotel Transsylvanie", {"Hotel": [{"id": 5, "title": "Hotel California", "release_date": "2000-01-01"}]}).status is ScanStatus.NOT_FOUND


# --- seizoensmappen (scan series --seizoenen) -------------------------------------------

from media_tools.application.services.season_folders import match_season_folders
from media_tools.domain.folder_names import DEFAULT_SUBTITLE_EXTS, parse_extensions, season_number_from_folder
from tests.unit.test_seasons import IDS, MZ, TM, TV, doctor_who, ok, rec, StubQueries
from media_tools.domain.models import SeasonOrder


@pytest.mark.parametrize("name, number", [
    ("Season 01", 1), ("Seizoen 3 (2012)", 3), ("S02", 2), ("Series 1", 1), ("Staffel 10", 10), ("Season.02", 2),
    ("Specials", 0), ("Season Specials", 0), ("Extras", None), ("S01E01", None), ("Season 1080p", None), ("Sherlock", None),
])
def test_seizoennummer_uit_mapnaam(name, number):
    assert season_number_from_folder(name) == number


def season_dir(name, videos):
    return ScannedFolder(f"/x/Serie/{name}", name, f"Serie/{name}", parse_folder_name(name), videos=videos)


def by_folder(results):
    return {(r.folder.name if r.folder else None, r.number): r for r in results}


def test_seizoensmappen_krijgen_seizoen_ids():
    folders = (season_dir("Season 01", 13), season_dir("Season 02", 12), season_dir("Extras", 3))
    res = by_folder(match_season_folders(doctor_who(), IDS, folders))
    s1 = res[("Season 01", 1)]
    assert s1.status is ScanStatus.OK and s1.ids == {TV: 12346, TM: 3624, MZ: 5001} and s1.year == 2005 and s1.episodes == 13
    s2 = res[("Season 02", 2)]
    assert s2.status is ScanStatus.CHECK and s2.ids[TV] == 12347 and "12 video's, 13 afleveringen" in s2.remark
    assert res[("Extras", None)].status is ScanStatus.SKIPPED


def test_dubbel_onbekend_en_ontbrekend_seizoen():
    folders = (season_dir("Season 1", 13), season_dir("S01", 13), season_dir("Season 7", 10), season_dir("Diversen", 2))
    res = by_folder(match_season_folders(doctor_who(), IDS, folders))
    assert res[("Season 1", 1)].status is ScanStatus.ERROR and "2 mappen" in res[("Season 1", 1)].remark
    assert res[("S01", 1)].status is ScanStatus.ERROR
    assert res[("Season 7", 7)].status is ScanStatus.NOT_FOUND and "wel: 0, 1, 2" in res[("Season 7", 7)].remark
    assert res[("Diversen", None)].status is ScanStatus.CHECK
    missing = res[(None, 2)]
    assert missing.status is ScanStatus.MISSING and missing.ids[TV] == 12347
    assert (None, 0) not in res  # specials zonder map worden niet gemeld


def test_dubbel_seizoennummer_bij_provider_geeft_geen_id():
    queries = StubQueries({SeasonOrder.DVD: {TV: ok(TV, rec(TV, 1, 900, SeasonOrder.DVD), rec(TV, 1, 901, SeasonOrder.DVD))}})
    r = match_season_folders(queries, IDS, (season_dir("Season 1", 5),), SeasonOrder.DVD)[0]
    assert r.status is ScanStatus.ERROR and TV not in r.ids and "meer dan eens" in r.remark


def test_zonder_tvdb_wordt_tmdb_gebruikt():
    queries = StubQueries({SeasonOrder.OFFICIAL: {TM: ok(TM, rec(TM, 1, 3624, year=2005, count=13))}})
    r = match_season_folders(queries, IDS, (season_dir("Season 1", 13),))[0]
    assert r.status is ScanStatus.OK and r.ids == {TM: 3624} and r.episodes == 13 and "TVDB niet beschikbaar" in r.remark


def test_extensies_uit_config(tmp_path):
    assert parse_extensions(".MKV, mp4,,.avi") == (".mkv", ".mp4", ".avi")
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"video_exts": ".mkv,.mp4", "subtitle_exts": [".srt"]}))
    cfg = load_app_config(path)
    assert cfg.video_exts == (".mkv", ".mp4") and cfg.subtitle_exts == (".srt",)
    path.write_text(json.dumps({"media": {}}))
    assert load_app_config(path).subtitle_exts == DEFAULT_SUBTITLE_EXTS
    path.write_text(json.dumps({"video_exts": ".mkv,.srt"}))
    with pytest.raises(ConfigError, match="subtitle_exts"):
        load_app_config(path)


def test_alleen_ondertitels_is_geen_mediamap_en_eigen_extensies(tmp_path):
    make_tree(tmp_path, "Film (2000)/film.mkv", "Film (2000)/film.srt", "Subs only (2001)/x.srt", "Raar (2002)/x.xyz")
    found = {f.name: f for f in scan_media(str(tmp_path))}
    assert found["Film (2000)"].role is FolderRole.MEDIA and found["Film (2000)"].subtitles == 1
    assert found["Subs only (2001)"].role is FolderRole.EMPTY and found["Raar (2002)"].role is FolderRole.EMPTY
    found = {f.name: f for f in scan_media(str(tmp_path), video_exts=(".xyz",))}
    assert found["Raar (2002)"].role is FolderRole.MEDIA and found["Film (2000)"].role is FolderRole.EMPTY


def test_cli_scan_series_seizoenen(cli_env, monkeypatch):
    import media_tools.cli_scan as cli_scan

    make_tree(cli_env / "TV", "Doctor Who (2005) {imdb-tt0436992}/Season 01/e1.mkv", "Doctor Who (2005) {imdb-tt0436992}/Season 01/e2.mkv",
              "Doctor Who (2005) {imdb-tt0436992}/Season 03/e1.mkv")

    class FakeIdent:
        def __init__(self, service):
            pass

        def resolve(self, kind, ids, cancel=None):
            from media_tools.domain.models import SeriesRecord
            record = SeriesRecord(TV, "Doctor Who", 2005, IDS)
            return IDS, {TV: LookupResult(TV, LookupStatus.FOUND, record)}

    monkeypatch.setattr(cli_scan, "IdentificationService", FakeIdent)
    monkeypatch.setattr(cli_scan, "match_season_folders", lambda service, ids, folders, order: match_season_folders(doctor_who(), ids, folders, order))
    out = io.StringIO()
    code = main(["scan", "series", "--pad", str(cli_env / "TV"), "--seizoenen", "--csv", str(cli_env / "s.csv")], service=fast_service(KEYS, FakeTransport()), out=out)
    text = out.getvalue()
    assert code == 0
    assert "opgezocht met ID uit mapnaam" in text and "1 seizoen" not in text and "2 seizoenen" in text
    line = next(l for l in text.splitlines() if "Season 01" in l)
    assert "12346" in line and "3624" in line and "5001" in line and "LET OP" in line  # 2 video's, 13 afleveringen
    assert "Season 03" in text and "NIET GEVONDEN" in text and "ONTBREEKT" in text
    csv_lines = (cli_env / "s.csv").read_text(encoding="utf-8-sig").splitlines()
    assert csv_lines[0].startswith("Scanpad;Serie;Seizoensmap;Seiz;TVDB")


def test_specialsmap_is_seizoen_0():
    r = match_season_folders(doctor_who(), IDS, (season_dir("Specials", 4),))[0]
    assert r.number == 0 and r.ids[TV] == 12345 and r.episodes is not None


# --- Jeroens naamgeving: serienaam + 'Season 01' + ID's + datum ---------------------------

BSG = "Battlestar Galactica (2004) {imdb-tt0407362}"


@pytest.mark.parametrize("name, number, season_id", [
    ("Battlestar Galactica Season 01 (2004) {imdb-tt0407362} {tvdbs-5951} 2026-02-25", 1, 5951),
    ("A Woman of Substance Season 01 (2026) {imdb-tt35060339} {tvdbs-2171581} 20261009", 1, 2171581),
    ("Tracker Season 03 (2024) {imdb-tt13875494} {tvdbs-2195904} 20260808", 3, 2195904),
    ("Doctor Who Specials", 0, None),
    ("Show S02", 2, None),
    ("Show S01E01", None, None),
    ("Four Seasons (1981)", None, None),
    ("Agents of S.H.I.E.L.D.", None, None),
])
def test_seizoen_met_serienaam_ervoor(name, number, season_id):
    assert season_number_from_folder(name) == number
    assert parse_folder_name(name).tvdb_season == season_id


def test_seizoensmappen_met_serienaam_horen_bij_de_serie(tmp_path):
    make_tree(tmp_path,
              f"{BSG}/Battlestar Galactica Season 01 (2004) {{imdb-tt0407362}} {{tvdbs-5951}} 2026-02-25/e1.mkv",
              f"{BSG}/Battlestar Galactica Season 02 (2004) {{imdb-tt0407362}} {{tvdbs-5952}} 2026-02-25/e1.mkv",
              "Tracker (2024) {imdb-tt13875494}/Tracker Season 02 (2024) {tvdbs-2}/e1.mkv",
              "Tracker (2024) {imdb-tt13875494}/Tracker Season 03 (2024) {tvdbs-2195904} 20260808/a.nfo",
              "Leverage Redemption (2021) {imdb-tt12197698}/Leverage Redemption Season 01/tvshow.nfo")
    units = scan_units(list(scan_media(str(tmp_path))), MediaKind.SERIES)
    assert [(u.folder.relative, u.note, u.identify) for u in units] == [
        (BSG, "2 seizoenen", True),
        ("Leverage Redemption (2021) {imdb-tt12197698}", "", False),
        ("Tracker (2024) {imdb-tt13875494}", "2 seizoenen", True),
    ]
    assert units[0].folder.parsed.ids.imdb == "tt0407362"
    assert units[1].folder.role is FolderRole.EMPTY
    empty_season = next(s for s in units[2].seasons if "03" in s.name)
    assert empty_season.role is FolderRole.EMPTY and empty_season.other_exts == (".nfo",)


def test_tvdbs_in_mapnaam_wordt_vergeleken():
    good = season_dir("Show Season 01 (2005) {tvdbs-12346}", 13)
    wrong = season_dir("Show Season 02 (2006) {tvdbs-999}", 13)
    res = by_folder(match_season_folders(doctor_who(), IDS, (good, wrong)))
    assert res[(good.name, 1)].status is ScanStatus.OK and "tvdbs in mapnaam klopt" in res[(good.name, 1)].remark
    assert res[(wrong.name, 2)].status is ScanStatus.MISMATCH and "999" in res[(wrong.name, 2)].remark


def test_lege_seizoensmap_krijgt_ids_en_status_leeg():
    empty = ScannedFolder("/x/S/Season 2", "Season 2", "S/Season 2", parse_folder_name("Season 2"), role=FolderRole.EMPTY,
                          other_exts=(".nfo",))
    r = match_season_folders(doctor_who(), IDS, (empty,))
    r = next(x for x in r if x.folder is empty)
    assert r.status is ScanStatus.EMPTY and r.ids[TV] == 12347 and "wel: .nfo" in r.remark
