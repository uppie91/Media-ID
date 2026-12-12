"""Compositieroot: bouwt providers en services uit de configuratie."""

from __future__ import annotations

from collections.abc import Callable

from media_tools.application.ports.cache_store import CacheStore
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.infrastructure.cache.caching_provider import (
    CachingProvider,
    fingerprint,
)
from media_tools.infrastructure.cache.memory import MemoryTTLCache
from media_tools.infrastructure.config.app_config import CacheSettings
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpClient, RequestsTransport, Transport
from media_tools.infrastructure.providers.omdb import OMDbProvider
from media_tools.infrastructure.providers.tmdb import TMDbProvider
from media_tools.infrastructure.providers.tvdb import TVDBProvider
from media_tools.infrastructure.providers.tvmaze import TVMazeProvider

# Startwaarden (spec §3.9.9): voorstellen, geen gemeten optimum.
# TVMaze: max. 20 verzoeken per 10 s; 0,5 s interval blijft daar ruim onder.
MIN_INTERVAL = {"tmdb": 0.25, "omdb": 0.5, "tvdb": 0.4, "tvmaze": 0.5}


HttpFactory = Callable[[str, Transport], HttpClient]


def _default_http(name: str, transport: Transport) -> HttpClient:
    return HttpClient(name, transport, min_interval=MIN_INTERVAL[name])


def build_providers(credentials: Credentials, transport: Transport | None = None, http_factory: HttpFactory | None = None):
    transport = transport or RequestsTransport()
    make = http_factory or _default_http
    return [
        TMDbProvider(make("tmdb", transport), token=credentials.tmdb_token, api_key=credentials.tmdb_api_key),
        OMDbProvider(make("omdb", transport), api_key=credentials.omdb_api_key),
        TVDBProvider(make("tvdb", transport), api_key=credentials.tvdb_api_key, pin=credentials.tvdb_pin),
        TVMazeProvider(make("tvmaze", transport)),
    ]


def _fingerprints(credentials: Credentials) -> dict[str, str]:
    return {
        "tmdb": fingerprint(credentials.tmdb_token, credentials.tmdb_api_key),
        "omdb": fingerprint(credentials.omdb_api_key),
        "tvdb": fingerprint(credentials.tvdb_api_key, credentials.tvdb_pin),
        "tvmaze": fingerprint(),
    }


def make_cache(settings: CacheSettings | None) -> CacheStore | None:
    """De opslag achter de cache. Nu in het geheugen (per opdracht); een andere opslag
    (op schijf, of één cache per GUI-sessie) kan hier worden gekozen."""
    settings = settings or CacheSettings()
    if not settings.enabled:
        return None
    return MemoryTTLCache(settings.ttl, settings.negative_ttl, settings.max_entries)


def build_query_service(
    credentials: Credentials,
    transport: Transport | None = None,
    http_factory: HttpFactory | None = None,
    cache: CacheStore | None = None,
) -> MetadataQueryService:
    """Zonder ``cache`` gaat elke opvraging live; met ``cache`` wordt elke provider omhuld."""
    providers = build_providers(credentials, transport, http_factory)
    if cache is not None:
        prints = _fingerprints(credentials)
        providers = [CachingProvider(p, cache, prints.get(p.name.value, "")) for p in providers]
    return MetadataQueryService(providers, cache)
