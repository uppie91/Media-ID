"""Mappen scannen (alleen-lezen) en per filmmap de ID's zoeken. Alles offline met tijdelijke mappen."""

from __future__ import annotations

import io
import json
import os

import pytest

from media_tools.application.services.folder_identification import ScanStatus, identify_folder
from media_tools.application.services.identification_service import Identification
from media_tools.cli import main
from media_tools.domain.folder_names import ScannedFolder, parse_folder_name
from media_tools.domain.models import Candidate, LookupResult, LookupStatus, MediaKind, ProviderIds, ProviderName
from media_tools.infrastructure.config.app_config import AppConfig, ConfigError, load_app_config, write_config_template
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.filesystem.folder_scanner import scan_folders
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
    for p in paths:
        os.makedirs(os.path.join(root, *p.split("/")), exist_ok=True)


def test_scan_vindt_filmmappen_en_daalt_af_in_groeperingsmappen(tmp_path):
    make_tree(tmp_path,
              "The Matrix (1999)/Subs",
              "A-D/Avatar (2009)/Extras",
              "A-D/Dune (2021)",
              "1917",
              ".hidden (2000)", "@eaDir", "#recycle", "System Volume Information")
    (tmp_path / "losse film.mkv").write_text("x")
    found = list(scan_folders(str(tmp_path)))
    assert [f.relative for f in found] == ["1917", os.path.join("A-D", "Avatar (2009)"), os.path.join("A-D", "Dune (2021)"), "The Matrix (1999)"]
    assert found[1].parsed.title == "Avatar" and found[1].path == os.path.join(str(tmp_path), "A-D", "Avatar (2009)")


def test_scan_respecteert_diepte(tmp_path):
    make_tree(tmp_path, "A-D/Avatar (2009)")
    assert [f.relative for f in scan_folders(str(tmp_path), max_depth=1)] == ["A-D"]


def test_scan_wijzigt_niets(tmp_path):
    make_tree(tmp_path, "The Matrix (1999)/Subs", "A-D/Avatar (2009)")
    before = sorted((d, tuple(sorted(f)), tuple(sorted(s))) for d, f, s in os.walk(tmp_path))
    mtimes = {p: os.stat(p).st_mtime_ns for p, _, _ in os.walk(tmp_path)}
    list(scan_folders(str(tmp_path)))
    assert sorted((d, tuple(sorted(f)), tuple(sorted(s))) for d, f, s in os.walk(tmp_path)) == before
    assert {p: os.stat(p).st_mtime_ns for p, _, _ in os.walk(tmp_path)} == mtimes


def test_onbereikbaar_pad_geeft_foutregel(tmp_path):
    found = list(scan_folders(str(tmp_path / "bestaat-niet")))
    assert len(found) == 1 and found[0].error == "pad bestaat niet of is niet bereikbaar"


def test_onleesbare_submap_geeft_foutregel():
    def listdir(path):
        if path == "root":
            return [("Geheim", "root/Geheim"), ("Up (2009)", "root/Up (2009)")]
        raise PermissionError(13, "denied")
    found = list(scan_folders("root", listdir=listdir))
    assert [(f.name, f.error) for f in found] == [("Geheim", "geen toegang"), ("Up (2009)", None)]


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
    make_tree(films, "Asterix and Cleopatra (1968)/Subs")
    (cli_env / "config.json").write_text(json.dumps({"media": {"films": [str(films)]}}))
    code, out = run(["scan", "films", "--csv", str(cli_env / "uit.csv")])
    assert code == 0
    line = next(l for l in out.splitlines() if l.startswith("Asterix and Cleopatra (1968)"))
    assert "Asterix and Cleopatra" in line and "1968" in line and "tt0062687" in line and "9929" in line and "OK" in line
    assert "Filmmappen: 1 (alleen mapnamen gelezen" in out
    csv_text = (cli_env / "uit.csv").read_text(encoding="utf-8-sig")
    assert csv_text.splitlines()[0].startswith("Scanpad;Map;Gevonden titel;Jaar;IMDb")
    assert "tt0062687" in csv_text
    assert sorted(os.listdir(films / "Asterix and Cleopatra (1968)")) == ["Subs"]


def test_cli_scan_max_en_json(cli_env):
    make_tree(cli_env / "F", "Asterix and Cleopatra (1968)", "Zzz Onbekend (1950)")
    code, out = run(["scan", "films", "--pad", str(cli_env / "F"), "--max", "1", "--json"])
    data = json.loads(out)
    assert code == 0 and len(data) == 1 and data[0]["imdb"] == "tt0062687" and data[0]["jaar_uit_map"] == 1968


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
