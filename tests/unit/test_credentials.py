from __future__ import annotations

import json
from pathlib import Path

import pytest

from media_tools.infrastructure.config.credentials import (
    Credentials,
    CredentialsError,
    default_secrets_path,
    load_credentials,
    write_template,
)


def test_bestand_wordt_gelezen(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps({"tmdb_token": " tok ", "omdb_api_key": "", "onbekend": "x"}), encoding="utf-8")
    creds = load_credentials(path, env={})
    assert creds.tmdb_token == "tok"
    assert creds.omdb_api_key is None
    assert not hasattr(creds, "onbekend")


def test_omgevingsvariabele_gaat_voor(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps({"tvdb_api_key": "uit-bestand"}), encoding="utf-8")
    creds = load_credentials(path, env={"MEDIA_ID_TVDB_API_KEY": "uit-env"})
    assert creds.tvdb_api_key == "uit-env"


def test_ontbrekend_bestand_geeft_lege_sleutels(tmp_path):
    assert load_credentials(tmp_path / "bestaat-niet.json", env={}) == Credentials()


def test_ongeldige_json_lekt_geen_inhoud(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text('{"tmdb_token": "GEHEIM123", }', encoding="utf-8")
    with pytest.raises(CredentialsError) as exc:
        load_credentials(path, env={})
    assert "GEHEIM123" not in str(exc.value)


def test_geen_object(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(CredentialsError):
        load_credentials(path, env={})


def test_repr_toont_geen_waarden():
    creds = Credentials(tmdb_token="GEHEIM123", omdb_api_key="GEHEIM456")
    assert "GEHEIM" not in repr(creds) and "GEHEIM" not in str(creds)
    assert creds.summary()["tmdb_token"] is True
    assert creds.summary()["tvdb_pin"] is False


def test_template_overschrijft_nooit(tmp_path):
    path = tmp_path / "sub" / "secrets.json"
    assert write_template(path) is True
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"tmdb_token", "tmdb_api_key", "omdb_api_key", "tvdb_api_key", "tvdb_pin"}
    path.write_text('{"tmdb_token": "bewaard"}', encoding="utf-8")
    assert write_template(path) is False
    assert "bewaard" in path.read_text(encoding="utf-8")


def test_standaardpad_is_applicatiemap():
    import media_tools

    app_dir = Path(media_tools.__file__).resolve().parent.parent
    assert default_secrets_path({}) == app_dir / "secrets.json"


def test_secrets_json_staat_in_gitignore():
    import media_tools

    gitignore = Path(media_tools.__file__).resolve().parent.parent / ".gitignore"
    regels = gitignore.read_text(encoding="utf-8").splitlines()
    assert "secrets.json" in regels


def test_standaardpad_override(tmp_path):
    target = tmp_path / "x.json"
    assert default_secrets_path({"MEDIA_ID_SECRETS_FILE": str(target)}) == target
