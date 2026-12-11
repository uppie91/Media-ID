"""Compositieroot: bouwt providers en services uit de configuratie."""

from __future__ import annotations

from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.infrastructure.config.credentials import Credentials
from media_tools.infrastructure.http import HttpClient, RequestsTransport, Transport
from media_tools.infrastructure.providers.omdb import OMDbProvider
from media_tools.infrastructure.providers.tmdb import TMDbProvider
from media_tools.infrastructure.providers.tvdb import TVDBProvider

# Startwaarden (spec §3.9.9): voorstellen, geen gemeten optimum.
MIN_INTERVAL = {"tmdb": 0.25, "omdb": 0.5, "tvdb": 0.4}


def build_providers(credentials: Credentials, transport: Transport | None = None):
    transport = transport or RequestsTransport()
    return [
        TMDbProvider(HttpClient("tmdb", transport, min_interval=MIN_INTERVAL["tmdb"]),
                     token=credentials.tmdb_token, api_key=credentials.tmdb_api_key),
        OMDbProvider(HttpClient("omdb", transport, min_interval=MIN_INTERVAL["omdb"]),
                     api_key=credentials.omdb_api_key),
        TVDBProvider(HttpClient("tvdb", transport, min_interval=MIN_INTERVAL["tvdb"]),
                     api_key=credentials.tvdb_api_key, pin=credentials.tvdb_pin),
    ]


def build_query_service(credentials: Credentials, transport: Transport | None = None) -> MetadataQueryService:
    return MetadataQueryService(build_providers(credentials, transport))
