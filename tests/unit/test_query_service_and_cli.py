from __future__ import annotations

import io
import json

import pytest

from media_tools.cli import main
from media_tools.domain.models import CancelToken, LookupStatus, MediaKind, ProviderName
from media_tools.infrastructure.config.credentials import Credentials
from tests.fakes import FakeTransport, fast_service, fixture, resp

ALL_KEYS = Credentials(tmdb_token="t", omdb_api_key="o", tvdb_api_key="v")


def transport() -> FakeTransport:
    return (FakeTransport()
            .add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_movie.json")))
            .add("GET", "/", resp(200, fixture("omdb/search_movie.json")))
            .add("POST", "/v4/login", resp(200, fixture("tvdb/login.json")))
            .add("GET", "/3/configuration", resp(200, {"images": {}}))
            .add("GET", "/shows/1", resp(200, {"id": 1, "name": "Under the Dome"}))
            .add("GET", "/v4/series/81189/episodes/official", resp(200, fixture("tvdb/episodes_s1_page1.json"))))


def run(argv, creds=ALL_KEYS, t=None):
    out = io.StringIO()
    code = main(argv, service=fast_service(creds, t or transport()), out=out)
    return code, out.getvalue()


def test_service_vraagt_elke_provider_apart():
    service = fast_service(ALL_KEYS, transport())
    results = service.search(MediaKind.MOVIE, "The Matrix", 1999)
    assert results[ProviderName.TMDB].ok and results[ProviderName.OMDB].ok
    assert results[ProviderName.TVDB].status is LookupStatus.UNSUPPORTED


def test_service_filter_en_annuleren():
    service = fast_service(ALL_KEYS, transport())
    assert list(service.search(MediaKind.MOVIE, "x", only=[ProviderName.OMDB])) == [ProviderName.OMDB]
    token = CancelToken()
    token.cancel()
    assert all(r.status is LookupStatus.CANCELLED for r in service.search(MediaKind.MOVIE, "x", cancel=token).values())


def test_cli_zoek_film_tekst():
    code, out = run(["query", "film", "The Matrix", "--jaar", "1999", "--zoeken"])
    assert code == 0
    assert "[TMDB] OK" in out and "The Matrix (1999)  tmdb=603" in out
    assert "[OMDB] OK" in out and "imdb=tt0133093" in out
    assert "[TVDB] n.v.t." in out


def test_cli_json_uitvoer():
    code, out = run(["query", "film", "The Matrix", "--provider", "tmdb", "--json"])
    data = json.loads(out)
    assert list(data) == ["tmdb"] and data["tmdb"]["status"] == "found"
    assert data["tmdb"]["value"][0]["ids"]["tmdb"] == 603


def test_cli_afleveringen():
    code, out = run(["query", "afleveringen", "--tvdb", "81189", "--seizoen", "1", "--provider", "tvdb"])
    assert code == 0 and "S01E02  Cat's in the Bag...  (2008-01-27)" in out


def test_cli_zonder_sleutels_meldt_per_provider():
    code, out = run(["query", "film", "x"], creds=Credentials())
    assert code == 1 and out.count("] geen sleutel") == 3


def test_cli_status():
    code, out = run(["status"])
    assert code == 0 and out.count(" OK") == 4 and "[TVMAZE] OK" in out


def test_cli_ongeldig_imdb():
    with pytest.raises(SystemExit):
        run(["query", "serie", "--imdb", "abc"])


def test_cli_seizoenen_zonder_id():
    code, _ = run(["query", "seizoenen"])
    assert code == 2


def test_cli_config_init_en_toon(tmp_path, monkeypatch):
    path = tmp_path / "secrets.json"
    monkeypatch.setenv("MEDIA_ID_SECRETS_FILE", str(path))
    for var in ("MEDIA_ID_TMDB_TOKEN", "MEDIA_ID_OMDB_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    out = io.StringIO()
    assert main(["config", "init"], out=out) == 0 and "Aangemaakt" in out.getvalue()
    path.write_text('{"tmdb_token": "GEHEIM"}', encoding="utf-8")
    out = io.StringIO()
    assert main(["config", "init"], out=out) == 0 and "niet overschreven" in out.getvalue()
    out = io.StringIO()
    main(["config", "toon"], out=out)
    assert "tmdb_token     ingevuld" in out.getvalue() and "GEHEIM" not in out.getvalue()


def test_versie():
    out = io.StringIO()
    assert main(["--version"], out=out) == 0 and "Media-ID" in out.getvalue()


def test_cli_meldt_alleen_echte_herhalingen():
    from media_tools.cli import _print_results
    from media_tools.domain.models import LookupResult

    out = io.StringIO()
    _print_results({ProviderName.TMDB: LookupResult(ProviderName.TMDB, LookupStatus.FOUND, value="x", attempts=2, retries=0)}, out, 10)
    assert "poging" not in out.getvalue()
    out = io.StringIO()
    _print_results({ProviderName.TMDB: LookupResult(ProviderName.TMDB, LookupStatus.FOUND, value="x", attempts=2, retries=1)}, out, 10)
    assert "(na 1 herhaalde poging)" in out.getvalue()
