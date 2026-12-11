from __future__ import annotations

import threading

import pytest

from media_tools.domain.models import CancelToken, LookupResult, LookupStatus, ProviderIds, ProviderName, normalize_imdb_id, parse_year


@pytest.mark.parametrize(
    "raw, expected",
    [("tt0133093", "tt0133093"), (" TT0133093 ", "tt0133093"), ("133093", "tt0133093"), ("tt12345678", "tt12345678"),
     ("tt123", None), ("abc", None), ("", None), (None, None)],
)
def test_normalize_imdb_id(raw, expected):
    assert normalize_imdb_id(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [(1999, 1999), ("1999-03-31", 1999), ("2008–2013", 2008), ("2019–", 2019), ("", None), ("N/A", None), (None, None), ("0001", None)],
)
def test_parse_year(raw, expected):
    assert parse_year(raw) == expected


def test_lookup_result_ok_alleen_bij_found():
    assert LookupResult(ProviderName.TMDB, LookupStatus.FOUND, value=1).ok
    for status in LookupStatus:
        if status is not LookupStatus.FOUND:
            assert not LookupResult(ProviderName.TMDB, status).ok


def test_provider_ids_leeg():
    assert ProviderIds().is_empty()
    assert not ProviderIds(tvdb=1).is_empty()


def test_cancel_token_onderbreekt_wachten():
    token = CancelToken()
    threading.Timer(0.01, token.cancel).start()
    assert token.wait(5) is True
    assert token.cancelled
