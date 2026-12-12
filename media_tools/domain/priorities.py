"""Prioriteitsmatrix per veld (spec §3.9.6). Dit is de enige plek waar die volgorde staat.

Per veld: de volgorde van providers (eerste met een waarde wint), het soort vergelijking en
eventueel welke providers onderling vergeleken worden. Een provider die niet in ``order``
staat, wordt alleen gebruikt als geen enkele provider uit ``order`` een waarde heeft.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from media_tools.domain.models import ProviderName

TMDB, OMDB, TVDB, TVMAZE = ProviderName.TMDB, ProviderName.OMDB, ProviderName.TVDB, ProviderName.TVMAZE


class Kind(str, Enum):
    TITLE = "titel"  # genormaliseerd vergelijken (hoofdletters, accenten, leestekens)
    YEAR = "jaar"  # 1 jaar verschil = klein verschil
    DATE = "datum"  # 1 dag verschil telt niet (tijdzone)
    RUNTIME = "looptijd"  # tot 5 minuten verschil telt niet
    TEXT = "tekst"  # overview: kiezen, nooit als conflict melden
    LIST = "lijst"  # genres: kiezen, nooit als conflict melden
    RATING = "rating"  # andere schaal/publiek: kiezen, nooit als conflict melden
    ID = "id"  # ander ID = ernstig conflict
    EXACT = "exact"  # aantallen e.d.


@dataclass(frozen=True)
class FieldRule:
    order: tuple[ProviderName, ...]
    kind: Kind
    required: bool = False  # telt mee in ``missing_fields`` als geen enkele bron het levert
    compare: frozenset[ProviderName] | None = None  # alleen deze providers onderling vergelijken


MOVIE_FIELDS: dict[str, FieldRule] = {
    "title": FieldRule((TMDB, OMDB), Kind.TITLE, required=True),
    "original_title": FieldRule((TMDB, OMDB), Kind.TITLE),
    "year": FieldRule((TMDB, OMDB), Kind.YEAR, required=True),
    "overview": FieldRule((TMDB, OMDB), Kind.TEXT),
    "runtime_minutes": FieldRule((TMDB, OMDB), Kind.RUNTIME),
    "genres": FieldRule((TMDB, OMDB), Kind.LIST),
    "rating": FieldRule((OMDB, TMDB), Kind.RATING),
    "votes": FieldRule((OMDB, TMDB), Kind.RATING),
    "imdb": FieldRule((OMDB, TMDB), Kind.ID, required=True),
    "tmdb": FieldRule((TMDB, OMDB), Kind.ID, required=True),  # exclusief TMDb; anderen alleen als terugval
}

SERIES_FIELDS: dict[str, FieldRule] = {
    "title": FieldRule((TMDB, TVDB, OMDB, TVMAZE), Kind.TITLE, required=True),
    # TVDB geeft de titel in de originele taal (soms in een ander schrift): niet vergelijken
    "original_title": FieldRule((TMDB, TVDB, OMDB, TVMAZE), Kind.TITLE, compare=frozenset({TMDB, OMDB, TVMAZE})),
    "year": FieldRule((TMDB, TVDB, OMDB, TVMAZE), Kind.YEAR, required=True),
    "overview": FieldRule((TMDB, TVDB, OMDB, TVMAZE), Kind.TEXT),
    "genres": FieldRule((TMDB, TVDB, OMDB, TVMAZE), Kind.LIST),
    "rating": FieldRule((OMDB, TMDB, TVMAZE, TVDB), Kind.RATING),
    "votes": FieldRule((OMDB, TMDB, TVMAZE, TVDB), Kind.RATING),
    "season_count": FieldRule((TMDB, TVDB, TVMAZE, OMDB), Kind.TEXT),  # telwijze verschilt (specials): niet melden
    "imdb": FieldRule((OMDB, TMDB, TVDB, TVMAZE), Kind.ID, required=True),
    "tmdb": FieldRule((TMDB, TVDB, TVMAZE, OMDB), Kind.ID, required=True),
    "tvdb": FieldRule((TVDB, TMDB, TVMAZE, OMDB), Kind.ID, required=True),
    "tvmaze": FieldRule((TVMAZE, TMDB, TVDB, OMDB), Kind.ID),
}

SEASON_FIELDS: dict[str, FieldRule] = {
    "name": FieldRule((TVDB, TMDB, TVMAZE), Kind.TEXT),
    "year": FieldRule((TVDB, TMDB, TVMAZE), Kind.YEAR),
    "episode_count": FieldRule((TVDB, TMDB, TVMAZE), Kind.EXACT),
}

# Afleveringstitel in de originele taal: TVDB > TMDb > TVMaze > OMDb. TVMaze en OMDb zijn
# meestal Engelstalig; alleen TVDB en TMDb (beide in de originele taal) worden vergeleken.
_ORIGINAL_LANGUAGE = frozenset({TVDB, TMDB})

EPISODE_FIELDS: dict[str, FieldRule] = {
    "title": FieldRule((TVDB, TMDB, TVMAZE, OMDB), Kind.TITLE, required=True, compare=_ORIGINAL_LANGUAGE),
    "aired": FieldRule((TVDB, TMDB, TVMAZE, OMDB), Kind.DATE, required=True),
    "overview": FieldRule((TMDB, TVDB, TVMAZE, OMDB), Kind.TEXT),
    "runtime_minutes": FieldRule((TVDB, TMDB, TVMAZE, OMDB), Kind.RUNTIME),
    "imdb": FieldRule((OMDB, TVDB, TMDB, TVMAZE), Kind.ID),
}
