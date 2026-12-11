"""
metadata — P1 kwaliteitslaag voor metadata-bronnen.

Publieke API:
    from metadata.orchestrator import MetadataOrchestrator
    from metadata.models import MovieMeta, SeriesMeta, SeasonMeta, EpisodeMeta
    from metadata.mediainfo import MediaInfoResolver, MediaInfoResult
    from metadata.providers.tmdb import TMDbProvider
"""

from metadata.models import MovieMeta, SeriesMeta, SeasonMeta, EpisodeMeta
from metadata.orchestrator import MetadataOrchestrator
from metadata.mediainfo import MediaInfoResolver, MediaInfoResult

__all__ = [
    "MovieMeta",
    "SeriesMeta",
    "SeasonMeta",
    "EpisodeMeta",
    "MetadataOrchestrator",
    "MediaInfoResolver",
    "MediaInfoResult",
]
