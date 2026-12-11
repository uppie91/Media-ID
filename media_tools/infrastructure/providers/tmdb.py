"""TMDb-adapter (API v3). Primair voor film- en seriestructuur.

Authenticatie: bij voorkeur het v4-leestoken als Bearer-header, anders de v3-API-sleutel als parameter.
TMDb kent alleen de uitzendvolgorde; andere seizoensvolgorden geven ``UNSUPPORTED``.
"""

from __future__ import annotations

from typing import Any

from media_tools.domain.models import (
    CancelToken,
    Candidate,
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    MediaKind,
    MovieRecord,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
    SeriesRecord,
    normalize_imdb_id,
    parse_year,
)
from media_tools.infrastructure.http import HttpClient
from media_tools.infrastructure.providers.base import (
    BaseProvider,
    ProviderFailure,
    as_float,
    as_int,
    as_text,
    guarded,
    require,
)

BASE_URL = "https://api.themoviedb.org/3"


class TMDbProvider(BaseProvider):
    name = ProviderName.TMDB

    def __init__(self, http: HttpClient, *, token: str | None = None, api_key: str | None = None, language: str | None = None):
        super().__init__(http)
        self._token = token
        self._api_key = api_key
        self._language = language

    @property
    def configured(self) -> bool:
        return bool(self._token or self._api_key)

    # --- intern -----------------------------------------------------------------

    def _call(self, path: str, params: dict[str, Any] | None = None, cancel: CancelToken | None = None, not_found: str = "Niet gevonden") -> Any:
        params = dict(params or {})
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        else:
            params["api_key"] = self._api_key
        if self._language:
            params.setdefault("language", self._language)
        return self._get_json(f"{BASE_URL}{path}", params, headers, cancel, not_found)

    def _resolve_tmdb_id(self, kind: MediaKind, ids: ProviderIds, cancel: CancelToken | None) -> int:
        if ids.tmdb is not None:
            return ids.tmdb
        imdb = normalize_imdb_id(ids.imdb)
        if imdb:
            data = self._call(f"/find/{imdb}", {"external_source": "imdb_id"}, cancel)
            key = "movie_results" if kind is MediaKind.MOVIE else "tv_results"
            hits = data[key]
            if not hits:
                raise ProviderFailure(LookupStatus.NOT_FOUND, f"Geen {kind.value} bij TMDb voor {imdb}")
            return int(hits[0]["id"])
        if ids.tvdb is not None and kind is MediaKind.SERIES:
            data = self._call(f"/find/{ids.tvdb}", {"external_source": "tvdb_id"}, cancel)
            hits = data["tv_results"]
            if not hits:
                raise ProviderFailure(LookupStatus.NOT_FOUND, f"Geen serie bij TMDb voor TVDB-ID {ids.tvdb}")
            return int(hits[0]["id"])
        raise ProviderFailure(LookupStatus.INVALID_INPUT, "Geef een TMDb-ID, IMDb-ID of (voor series) TVDB-ID op")

    # --- contract ---------------------------------------------------------------

    @guarded
    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        data = self._call("/configuration", cancel=cancel)
        if not isinstance(data.get("images"), dict):
            raise ValueError("onverwacht configuratie-antwoord")
        return self._found("Sleutel werkt")

    @guarded
    def search(self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None) -> LookupResult[tuple[Candidate, ...]]:
        require(bool(title and title.strip()), "Titel is leeg")
        if kind is MediaKind.MOVIE:
            params: dict[str, Any] = {"query": title.strip(), "include_adult": "false"}
            if year:
                params["year"] = year
            data = self._call("/search/movie", params, cancel)
        else:
            params = {"query": title.strip(), "include_adult": "false"}
            if year:
                params["first_air_date_year"] = year
            data = self._call("/search/tv", params, cancel)
        candidates = tuple(
            Candidate(
                provider=self.name,
                kind=kind,
                title=item.get("title") or item.get("name") or "",
                year=parse_year(item.get("release_date") if kind is MediaKind.MOVIE else item.get("first_air_date")),
                ids=ProviderIds(tmdb=int(item["id"])),
                overview=as_text(item.get("overview")),
                original_title=as_text(item.get("original_title") or item.get("original_name")),
            )
            for item in data["results"]
        )
        if not candidates:
            return self._status(LookupStatus.NOT_FOUND, f"Geen resultaten voor '{title}'")
        return self._found(candidates)

    @guarded
    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[MovieRecord]:
        tmdb_id = self._resolve_tmdb_id(MediaKind.MOVIE, ids, cancel)
        data = self._call(f"/movie/{tmdb_id}", {"append_to_response": "external_ids"}, cancel, f"Film {tmdb_id} niet gevonden bij TMDb")
        imdb = normalize_imdb_id(data.get("imdb_id") or (data.get("external_ids") or {}).get("imdb_id"))
        return self._found(
            MovieRecord(
                provider=self.name,
                title=data["title"],
                year=parse_year(data.get("release_date")),
                ids=ProviderIds(imdb=imdb, tmdb=int(data["id"])),
                overview=as_text(data.get("overview")),
                runtime_minutes=as_int(data.get("runtime")) or None,
                genres=tuple(g["name"] for g in data.get("genres") or []),
                rating=as_float(data.get("vote_average")),
                votes=as_int(data.get("vote_count")),
                original_title=as_text(data.get("original_title")),
            )
        )

    @guarded
    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[SeriesRecord]:
        data = self._series_raw(ids, cancel)
        ext = data.get("external_ids") or {}
        return self._found(
            SeriesRecord(
                provider=self.name,
                title=data["name"],
                year=parse_year(data.get("first_air_date")),
                ids=ProviderIds(imdb=normalize_imdb_id(ext.get("imdb_id")), tmdb=int(data["id"]), tvdb=as_int(ext.get("tvdb_id"))),
                overview=as_text(data.get("overview")),
                genres=tuple(g["name"] for g in data.get("genres") or []),
                rating=as_float(data.get("vote_average")),
                votes=as_int(data.get("vote_count")),
                season_count=as_int(data.get("number_of_seasons")),
                original_title=as_text(data.get("original_name")),
            )
        )

    def _original_language(self, tmdb_id: int, cancel: CancelToken | None) -> str | None:
        """Originele taal van de serie (bijv. 'nl'), zodat afleveringstitels in die taal komen.

        Zonder taal geeft TMDb Engelse titels. Lukt het opvragen niet inhoudelijk, dan volgt
        de standaardtaal; netwerk- en sleutelfouten gaan gewoon door.
        """
        try:
            data = self._call(f"/tv/{tmdb_id}", None, cancel, "Serie niet gevonden")
        except ProviderFailure as exc:
            if exc.status is LookupStatus.NOT_FOUND:
                return None
            raise
        lang = as_text(data.get("original_language")) if isinstance(data, dict) else None
        return lang.lower() if lang and len(lang) == 2 else None

    def _series_raw(self, ids: ProviderIds, cancel: CancelToken | None) -> dict[str, Any]:
        tmdb_id = self._resolve_tmdb_id(MediaKind.SERIES, ids, cancel)
        return self._call(f"/tv/{tmdb_id}", {"append_to_response": "external_ids"}, cancel, f"Serie {tmdb_id} niet gevonden bij TMDb")

    @guarded
    def get_seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[SeasonRecord, ...]]:
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "TMDb kent alleen de officiële (uitzend)volgorde")
        data = self._series_raw(ids, cancel)
        seasons = tuple(
            sorted(
                (
                    SeasonRecord(
                        provider=self.name,
                        number=int(s["season_number"]),
                        order=SeasonOrder.OFFICIAL,
                        provider_season_id=as_int(s.get("id")),
                        name=as_text(s.get("name")),
                        year=parse_year(s.get("air_date")),
                        episode_count=as_int(s.get("episode_count")),
                    )
                    for s in data.get("seasons") or []
                ),
                key=lambda s: s.number,
            )
        )
        if not seasons:
            return self._status(LookupStatus.NOT_FOUND, "Geen seizoenen gevonden")
        return self._found(seasons)

    @guarded
    def get_episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[EpisodeRecord, ...]]:
        require(season >= 0, "Seizoennummer moet 0 of hoger zijn")
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "TMDb kent alleen de officiële (uitzend)volgorde")
        tmdb_id = self._resolve_tmdb_id(MediaKind.SERIES, ids, cancel)
        language = self._original_language(tmdb_id, cancel)
        params = {"language": language} if language else None
        data = self._call(f"/tv/{tmdb_id}/season/{season}", params, cancel=cancel, not_found=f"Seizoen {season} niet gevonden bij TMDb")
        episodes = tuple(
            sorted(
                (
                    EpisodeRecord(
                        provider=self.name,
                        season=int(e.get("season_number", season)),
                        number=int(e["episode_number"]),
                        title=as_text(e.get("name")),
                        aired=as_text(e.get("air_date")),
                        overview=as_text(e.get("overview")),
                        runtime_minutes=as_int(e.get("runtime")),
                        provider_episode_id=as_int(e.get("id")),
                        rating=as_float(e.get("vote_average")),
                        language=language,
                    )
                    for e in data["episodes"]
                ),
                key=lambda e: e.number,
            )
        )
        if not episodes:
            return self._status(LookupStatus.NOT_FOUND, f"Geen afleveringen in seizoen {season}")
        return self._found(episodes)
