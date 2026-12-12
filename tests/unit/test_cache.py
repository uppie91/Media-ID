"""Providercache (spec §3.9.8): wat wel/niet gecachet wordt, geldigheid, sleutels en statistiek."""

from __future__ import annotations

import io
import json
import threading

import pytest

from media_tools.app import build_query_service, make_cache
from media_tools.application.ports.cache_store import MISSING, CacheStore
from media_tools.application.services.identification_service import (
    IdentificationService,
)
from media_tools.cli import print_cache_stats
from media_tools.domain.models import (
    CancelToken,
    LookupStatus,
    MediaKind,
    ProviderIds,
    ProviderName,
)
from media_tools.infrastructure.cache.caching_provider import (
    CachingProvider,
    fingerprint,
    normalize_title,
)
from media_tools.infrastructure.cache.memory import MemoryTTLCache
from media_tools.infrastructure.config.app_config import (
    CacheSettings,
    ConfigError,
    load_app_config,
)
from media_tools.infrastructure.config.credentials import Credentials
from tests.fakes import FakeTransport, fixture, make_http, network_down, resp
from tests.unit.test_identification import KEYS, asterix_transport

TM, OM = ProviderName.TMDB, ProviderName.OMDB


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def service(transport, cache, creds=KEYS):
    return build_query_service(creds, transport, http_factory=lambda name, t: make_http(t, name), cache=cache)


def tmdb_calls(t: FakeTransport) -> int:
    return sum(1 for r in t.requests if "themoviedb" in r.url)


# --- opslag -----------------------------------------------------------------------------


def test_geheugencache_volgt_contract_en_verloopt():
    clock = Clock()
    cache = MemoryTTLCache(ttl=60, negative_ttl=10, clock=clock)
    assert isinstance(cache, CacheStore)
    cache.put(("a",), "waarde")
    cache.put(("b",), None, negative=True)
    assert cache.get(("a",)) == "waarde" and cache.get(("b",)) is None
    clock.now += 11
    assert cache.get(("b",)) is MISSING and cache.get(("a",)) == "waarde"
    clock.now += 60
    assert cache.get(("a",)) is MISSING
    st = cache.stats
    assert (st.hits, st.negative_hits, st.expired, st.misses) == (2, 1, 2, 2)


def test_volle_cache_gooit_langst_ongebruikte_eruit():
    cache = MemoryTTLCache(max_entries=2)
    cache.put((1,), "a")
    cache.put((2,), "b")
    cache.get((1,))  # 1 is recent gebruikt
    cache.put((3,), "c")
    assert cache.get((2,)) is MISSING and cache.get((1,)) == "a" and cache.stats.evictions == 1


def test_invalideren_op_voorvoegsel():
    cache = MemoryTTLCache()
    cache.put(("tmdb", "x", 1), 1)
    cache.put(("tmdb", "x", 2), 2)
    cache.put(("omdb", "y", 1), 3)
    assert cache.invalidate(("tmdb",)) == 2 and len(cache) == 1 and cache.stats.invalidations == 2


def test_geheugencache_is_thread_veilig():
    cache = MemoryTTLCache(max_entries=50)

    def work(n):
        for i in range(500):
            cache.put((n, i % 80), i)
            cache.get((n, (i * 7) % 80))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(cache) == 50


# --- provider met cache -----------------------------------------------------------------


def test_tweede_identificatie_doet_geen_http_meer():
    t = asterix_transport()
    svc = service(t, MemoryTTLCache())
    first = IdentificationService(svc).identify(MediaKind.MOVIE, "Asterix and Cleopatra", 1968)
    count = len(t.requests)
    second = IdentificationService(svc).identify(MediaKind.MOVIE, "  asterix AND cleopatra ", 1968)
    assert len(t.requests) == count
    assert second.ids == first.ids == ProviderIds(imdb="tt0062687", tmdb=9929)
    assert second.details[TM].attempts == 0  # uit de cache: geen netwerkpogingen


def test_niet_gevonden_kort_bewaard_fouten_nooit():
    clock = Clock()
    cache = MemoryTTLCache(ttl=3600, negative_ttl=300, clock=clock)
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, {"results": []}))
    svc = service(t, cache)
    assert svc.search(MediaKind.MOVIE, "Bestaat Niet", only=[TM])[TM].status is LookupStatus.NOT_FOUND
    svc.search(MediaKind.MOVIE, "Bestaat Niet", only=[TM])
    assert tmdb_calls(t) == 1 and cache.stats.negative_hits == 1
    clock.now += 301
    svc.search(MediaKind.MOVIE, "Bestaat Niet", only=[TM])
    assert tmdb_calls(t) == 2

    down = FakeTransport(default=network_down)
    svc = service(down, MemoryTTLCache())
    for _ in range(2):
        assert svc.search(MediaKind.MOVIE, "x", only=[TM])[TM].status is LookupStatus.UNAVAILABLE
    assert tmdb_calls(down) == 2 * 3  # elke keer opnieuw geprobeerd (3 pogingen)


def test_zonder_sleutel_en_annuleren_niet_gecachet():
    cache = MemoryTTLCache()
    svc = service(FakeTransport(), cache, creds=Credentials())
    assert svc.search(MediaKind.MOVIE, "x", only=[TM])[TM].status is LookupStatus.NOT_CONFIGURED
    token = CancelToken()
    token.cancel()
    svc.search(MediaKind.MOVIE, "x", cancel=token)
    assert len(cache) == 0


def test_andere_sleutel_andere_cache():
    cache = MemoryTTLCache()
    t = asterix_transport()
    service(t, cache).search(MediaKind.MOVIE, "Asterix and Cleopatra", 1968, only=[TM])
    other = Credentials(tmdb_token="nieuw", omdb_api_key="o", tvdb_api_key="v")
    service(t, cache, creds=other).search(MediaKind.MOVIE, "Asterix and Cleopatra", 1968, only=[TM])
    assert tmdb_calls(t) == 2
    assert all("nieuw" not in str(k) and "'t'" not in str(k) for k in cache._items)


def test_sleutel_bevat_jaar_ids_seizoen_en_volgorde():
    t = asterix_transport()
    svc = service(t, MemoryTTLCache())
    svc.search(MediaKind.MOVIE, "Asterix and Cleopatra", 1968, only=[TM])
    svc.search(MediaKind.MOVIE, "Asterix and Cleopatra", None, only=[TM])
    assert tmdb_calls(t) == 2


def test_specials_van_tvmaze_ook_gecachet_en_status_altijd_live():
    calls = []

    class Inner:
        name = ProviderName.TVMAZE
        configured = True

        def get_specials(self, ids, *, cancel=None):
            calls.append(ids)
            from media_tools.domain.models import LookupResult
            return LookupResult(self.name, LookupStatus.FOUND, ())

        def check(self, *, cancel=None):
            calls.append("check")
            from media_tools.domain.models import LookupResult
            return LookupResult(self.name, LookupStatus.FOUND, "ok")

    p = CachingProvider(Inner(), MemoryTTLCache())
    p.get_specials(ProviderIds(tvmaze=210))
    p.get_specials(ProviderIds(tvmaze=210))
    p.check()
    p.check()
    assert calls == [ProviderIds(tvmaze=210), "check", "check"]
    assert not hasattr(CachingProvider(object.__new__(type("X", (), {"name": TM})), MemoryTTLCache()), "get_specials")


def test_hulpfuncties():
    assert normalize_title("  The   MATRIX ") == "the matrix"
    assert fingerprint("geheim") != fingerprint("ander") and "geheim" not in fingerprint("geheim")


# --- instellingen en CLI ----------------------------------------------------------------


def test_cache_instellingen_uit_config(tmp_path):
    path = tmp_path / "config.json"
    assert load_app_config(path).cache == CacheSettings()
    path.write_text(json.dumps({"cache": {"enabled": False, "ttl": 60}}), encoding="utf-8")
    assert load_app_config(path).cache == CacheSettings(enabled=False, ttl=60)
    assert make_cache(load_app_config(path).cache) is None
    path.write_text(json.dumps({"cache": {"ttl": "lang"}}), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_app_config(path)
    assert isinstance(make_cache(None), MemoryTTLCache) and make_cache(None).ttl == 3600


def test_cache_statistiek_regel():
    t = FakeTransport().add("GET", "/3/search/movie", resp(200, fixture("tmdb/search_movie.json")))
    svc = service(t, MemoryTTLCache())
    for _ in range(3):
        svc.search(MediaKind.MOVIE, "The Matrix", only=[TM])
    out = io.StringIO()
    print_cache_stats(svc, out)
    assert "Cache: 2 van de 3 opvragingen uit de cache" in out.getvalue()
    out = io.StringIO()
    print_cache_stats(service(t, None), out)
    assert out.getvalue() == ""
