"""Keuzelijst op de commandline bij meerdere series met dezelfde naam."""

from __future__ import annotations

import io

from media_tools.cli import main
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpRequest
from tests.fakes import FakeTransport, fast_service, resp

KEYS = Credentials(tmdb_token="t")  # alleen TMDb: houdt de nep-antwoorden overzichtelijk

SEARCH = {"results": [
    {"id": 57243, "name": "Doctor Who", "first_air_date": "2005-03-26"},
    {"id": 121, "name": "Doctor Who", "first_air_date": "1963-11-23"},
    {"id": 999, "name": "Doctor Who Confidential", "first_air_date": "2005-03-26"},
]}


def tv_detail(tmdb, name, date, imdb, tvdb):
    return {"id": tmdb, "name": name, "first_air_date": date, "external_ids": {"imdb_id": imdb, "tvdb_id": tvdb}}


def transport() -> FakeTransport:
    def search(request: HttpRequest):
        if "first_air_date_year" in request.params:
            year = str(request.params["first_air_date_year"])
            return resp(200, {"results": [r for r in SEARCH["results"] if r["first_air_date"].startswith(year)]})
        return resp(200, SEARCH)

    return (FakeTransport()
            .add("GET", "/3/search/tv", search)
            .add("GET", "/3/tv/57243", resp(200, tv_detail(57243, "Doctor Who", "2005-03-26", "tt0436992", 78804)))
            .add("GET", "/3/tv/121", resp(200, tv_detail(121, "Doctor Who", "1963-11-23", "tt0056751", 76107))))


def run(argv, answers=None):
    out = io.StringIO()
    asked: list[str] = []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return answers.pop(0)

    code = main(argv, service=fast_service(KEYS, transport()), out=out, ask=ask if answers is not None else None)
    return code, out.getvalue(), asked


def test_keuzelijst_met_nummers_jaren_en_ids():
    code, text, asked = run(["query", "serie", "Doctor Who"], answers=["2"])
    assert "Meerdere kandidaten voor 'Doctor Who'" in text
    lines = [line for line in text.splitlines() if "  Doctor Who  " in line]
    assert lines[0].split()[:2] == ["1", "Doctor"] and "1963  tt0056751        121    76107  tmdb" in lines[0]
    assert lines[1].split()[:2] == ["2", "Doctor"] and "2005  tt0436992      57243    78804  tmdb" in lines[1]
    assert "Confidential" not in text  # los woord erachter: geen vervolg of ondertitel
    assert asked and "1-2" in asked[0]
    assert code == 0
    assert "Gevonden: Doctor Who (2005)" in text
    assert "imdb=tt0436992 tmdb=57243 tvdb=78804" in text
    assert "Gekozen door gebruiker" in text


def test_enter_stopt_zonder_keuze():
    code, text, _ = run(["query", "serie", "Doctor Who"], answers=[""])
    assert code == 1 and "Niets gekozen." in text and "Gevonden:" not in text


def test_ongeldig_nummer():
    code, text, _ = run(["query", "serie", "Doctor Who"], answers=["7"])
    assert code == 1 and "Nummer 7 bestaat niet" in text


def test_geen_nummer():
    code, text, _ = run(["query", "serie", "Doctor Who"], answers=["abc"])
    assert code == 1 and "geen nummer" in text


def test_keuze_zonder_vragen():
    code, text, asked = run(["query", "serie", "Doctor Who", "--keuze", "1"], answers=[])
    assert code == 0 and asked == []
    assert "Gevonden: Doctor Who (1963)" in text and "tvdb=76107" in text


def test_niet_interactief_geeft_hint():
    code, text, _ = run(["query", "serie", "Doctor Who"])
    assert code == 1 and "--keuze N" in text


def test_met_jaar_geen_lijst():
    code, text, asked = run(["query", "serie", "Doctor Who", "--jaar", "2005"], answers=[])
    assert code == 0 and asked == [] and "Meerdere kandidaten" not in text
    assert "imdb=tt0436992" in text


def test_kies_toont_altijd_lijst():
    code, text, asked = run(["query", "serie", "Doctor Who", "--jaar", "2005", "--kies"], answers=["1"])
    assert "Meerdere kandidaten" in text and len(asked) == 1
    assert "Gevonden: Doctor Who (2005)" in text


def test_jaar_niet_dubbel_bij_tvdb_titel():
    from media_tools.cli import _line
    from media_tools.domain.models import ProviderIds, ProviderName, SeriesRecord

    record = SeriesRecord(ProviderName.TVDB, "Doctor Who (2005)", 2005, ProviderIds(tvdb=78804))
    assert _line(record).startswith("Doctor Who (2005)  tvdb=78804")
    other = SeriesRecord(ProviderName.TVDB, "Shameless (US)", 2011, ProviderIds(tvdb=161511))
    assert _line(other).startswith("Shameless (US) (2011)")


def test_gevonden_regel_zonder_dubbel_jaar():
    tvdb_only = Credentials(tvdb_api_key="v")
    t = (FakeTransport()
         .add("POST", "/v4/login", resp(200, {"data": {"token": "T"}}))
         .add("GET", "/v4/search", resp(200, {"data": [{"tvdb_id": "78804", "name": "Doctor Who (2005)", "year": "2005"}]}))
         .add("GET", "/v4/series/78804/extended", resp(200, {"data": {"id": 78804, "name": "Doctor Who (2005)", "year": "2005", "seasons": []}})))
    out = io.StringIO()
    main(["query", "serie", "Doctor Who", "--jaar", "2005"], service=fast_service(tvdb_only, t), out=out)
    assert "Gevonden: Doctor Who (2005)\n" in out.getvalue()
    assert "(2005) (2005)" not in out.getvalue()


def _film_transport(results):
    def search(request: HttpRequest):
        return resp(200, {"results": results})

    def detail(request: HttpRequest):
        tmdb = int(request.url.rsplit("/", 1)[1])
        hit = next(r for r in results if r["id"] == tmdb)
        return resp(200, {"id": tmdb, "title": hit["title"], "release_date": hit["release_date"], "imdb_id": None})

    t = FakeTransport().add("GET", "/3/search/movie", search)
    for r in results:
        t.add("GET", f"/3/movie/{r['id']}", detail)
    return t


DUNE = [
    {"id": 438631, "title": "Dune", "release_date": "2021-09-15"},
    {"id": 693134, "title": "Dune: Part Two", "release_date": "2024-02-27"},
    {"id": 841, "title": "Dune", "release_date": "1984-12-14"},
    {"id": 1170608, "title": "Dune: Part Three", "release_date": "2026-12-16"},
    {"id": 5, "title": "Dune Warriors", "release_date": "1991-01-01"},
    {"id": 6, "title": "Dunkirk", "release_date": "2017-07-19"},
]


def test_films_gelijke_titels_boven_vervolgdelen_eronder():
    out = io.StringIO()
    main(["query", "film", "Dune", "--keuze", "4"], service=fast_service(KEYS, _film_transport(DUNE)), out=out)
    text = out.getvalue()
    rows = [line for line in text.splitlines() if line.strip()[:1].isdigit() and line.rstrip().endswith("tmdb")]
    assert [line[7:47].strip() for line in rows] == ["Dune", "Dune", "Dune: Part Two", "Dune: Part Three"]
    assert [line[48:52] for line in rows] == ["1984", "2021", "2024", "2026"]
    assert "-- vervolgdelen en ondertitels --" in text
    assert "Warriors" not in text and "Dunkirk" not in text
    assert "Gevonden: Dune: Part Three (2026)" in text


def test_vervolgdelen_beperkt_tenzij_alles():
    many = [{"id": 1, "title": "Saga", "release_date": "2000-01-01"}] + [
        {"id": 100 + i, "title": f"Saga: Deel {i}", "release_date": f"{2001 + i}-01-01"} for i in range(12)
    ]
    out = io.StringIO()
    main(["query", "film", "Saga", "--kies"], service=fast_service(KEYS, _film_transport(many)), out=out, ask=lambda _: "")
    text = out.getvalue()
    assert "Saga: Deel 7" in text and "Saga: Deel 8" not in text
    assert "+4 minder bekende titels" in text
    out = io.StringIO()
    main(["query", "film", "Saga", "--kies", "--alles"], service=fast_service(KEYS, _film_transport(many)), out=out, ask=lambda _: "")
    assert "Saga: Deel 11" in out.getvalue() and "minder bekende" not in out.getvalue()
