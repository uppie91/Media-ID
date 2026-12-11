"""OMDb-adapter. Direct IMDb-ID-pad, IMDb-rating/stemmen en fallback.

OMDb geeft fouten vaak terug als HTTP 200 met ``"Response": "False"``; die worden hier
naar een expliciete status vertaald. OMDb kent alleen de officiële seizoensvolgorde.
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
from media_tools.infrastructure.http import HttpClient, HttpRequest
from media_tools.infrastructure.providers.base import (
    BaseProvider,
    ProviderFailure,
    as_float,
    as_int,
    as_text,
    guarded,
    require,
)

BASE_URL = "https://www.omdbapi.com/"

_TYPE = {MediaKind.MOVIE: "movie", MediaKind.SERIES: "series"}


def _runtime(value: Any) -> int | None:
    text = as_text(value)
    if not text:
        return None
    return as_int(text.split()[0])


def _date(value: Any) -> str | None:
    """OMDb-datum ('31 Mar 1999') of ISO-datum naar ISO, anders ``None``."""
    from datetime import datetime

    text = as_text(value)
    if not text:
        return None
    for fmt in ("%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


class OMDbProvider(BaseProvider):
    name = ProviderName.OMDB

    def __init__(self, http: HttpClient, *, api_key: str | None = None):
        super().__init__(http)
        self._api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def _call(self, params: dict[str, Any], cancel: CancelToken | None) -> dict[str, Any]:
        response = self._send(HttpRequest("GET", BASE_URL, {**params, "apikey": self._api_key, "r": "json"}), cancel)
        if response.status >= 400 and response.status not in (401,):
            self._interpret(response, "Niet gevonden")
        data = response.json()
        if not isinstance(data, dict):
            raise TypeError("OMDb-antwoord is geen object")
        if str(data.get("Response", "")).lower() == "false":
            self._raise_for_error(str(data.get("Error") or ""), response.status)
        elif response.status == 401:
            self._raise_for_error("Invalid API key!", 401)
        return data

    def _raise_for_error(self, error: str, status: int) -> None:
        low = error.lower()
        if "limit" in low:
            raise ProviderFailure(LookupStatus.RATE_LIMITED, "omdb: daglimiet bereikt")
        if "api key" in low or status == 401:
            raise ProviderFailure(LookupStatus.AUTH_FAILED, "omdb: sleutel geweigerd")
        if "not found" in low or "too many results" in low or "incorrect imdb id" in low:
            raise ProviderFailure(LookupStatus.NOT_FOUND, f"omdb: {error}")
        raise ProviderFailure(LookupStatus.INVALID_RESPONSE, f"omdb: {error or 'onbekende fout'}")

    def _require_imdb(self, ids: ProviderIds) -> str:
        imdb = normalize_imdb_id(ids.imdb)
        if not imdb:
            raise ProviderFailure(LookupStatus.UNSUPPORTED if ids.imdb is None else LookupStatus.INVALID_INPUT,
                                  "OMDb heeft een geldig IMDb-ID nodig (tt1234567)")
        return imdb

    def _check_type(self, data: dict[str, Any], kind: MediaKind, imdb: str) -> None:
        actual = str(data.get("Type", "")).lower()
        if actual and actual != _TYPE[kind]:
            raise ProviderFailure(LookupStatus.NOT_FOUND, f"{imdb} is bij OMDb een '{actual}', geen '{_TYPE[kind]}'")

    @guarded
    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        self._call({"i": "tt0000001"}, cancel)
        return self._found("Sleutel werkt")

    @guarded
    def search(self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None) -> LookupResult[tuple[Candidate, ...]]:
        require(bool(title and title.strip()), "Titel is leeg")
        params: dict[str, Any] = {"s": title.strip(), "type": _TYPE[kind]}
        if year:
            params["y"] = year
        data = self._call(params, cancel)
        candidates = tuple(
            Candidate(
                provider=self.name,
                kind=kind,
                title=item["Title"],
                year=parse_year(item.get("Year")),
                ids=ProviderIds(imdb=normalize_imdb_id(item.get("imdbID"))),
            )
            for item in data.get("Search") or []
        )
        if not candidates:
            return self._status(LookupStatus.NOT_FOUND, f"Geen resultaten voor '{title}'")
        return self._found(candidates)

    @guarded
    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[MovieRecord]:
        imdb = self._require_imdb(ids)
        data = self._call({"i": imdb, "plot": "short"}, cancel)
        self._check_type(data, MediaKind.MOVIE, imdb)
        return self._found(
            MovieRecord(
                provider=self.name,
                title=data["Title"],
                year=parse_year(data.get("Year")),
                ids=ProviderIds(imdb=normalize_imdb_id(data.get("imdbID")) or imdb),
                overview=as_text(data.get("Plot")),
                runtime_minutes=_runtime(data.get("Runtime")),
                genres=tuple(g.strip() for g in (as_text(data.get("Genre")) or "").split(",") if g.strip()),
                rating=as_float(data.get("imdbRating")),
                votes=as_int(as_text(data.get("imdbVotes"))),
            )
        )

    @guarded
    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[SeriesRecord]:
        imdb = self._require_imdb(ids)
        data = self._call({"i": imdb, "plot": "short"}, cancel)
        self._check_type(data, MediaKind.SERIES, imdb)
        return self._found(self._series_record(data, imdb))

    def _series_record(self, data: dict[str, Any], imdb: str) -> SeriesRecord:
        return SeriesRecord(
            provider=self.name,
            title=data["Title"],
            year=parse_year(data.get("Year")),
            ids=ProviderIds(imdb=normalize_imdb_id(data.get("imdbID")) or imdb),
            overview=as_text(data.get("Plot")),
            genres=tuple(g.strip() for g in (as_text(data.get("Genre")) or "").split(",") if g.strip()),
            rating=as_float(data.get("imdbRating")),
            votes=as_int(as_text(data.get("imdbVotes"))),
            season_count=as_int(as_text(data.get("totalSeasons"))),
        )

    @guarded
    def get_seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[SeasonRecord, ...]]:
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "OMDb kent alleen de officiële volgorde")
        imdb = self._require_imdb(ids)
        data = self._call({"i": imdb}, cancel)
        self._check_type(data, MediaKind.SERIES, imdb)
        total = self._series_record(data, imdb).season_count
        if not total:
            return self._status(LookupStatus.NOT_FOUND, "OMDb geeft geen aantal seizoenen")
        return self._found(tuple(SeasonRecord(self.name, n, SeasonOrder.OFFICIAL) for n in range(1, total + 1)))

    @guarded
    def get_episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[EpisodeRecord, ...]]:
        require(season >= 1, "OMDb kent geen seizoen 0 (specials)")
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "OMDb kent alleen de officiële volgorde")
        imdb = self._require_imdb(ids)
        data = self._call({"i": imdb, "Season": season}, cancel)
        episodes = []
        for item in data.get("Episodes") or []:
            number = as_int(item.get("Episode"))
            if number is None:
                continue
            episodes.append(
                EpisodeRecord(
                    provider=self.name,
                    season=as_int(data.get("Season")) or season,
                    number=number,
                    title=as_text(item.get("Title")),
                    aired=_date(item.get("Released")),
                    imdb=normalize_imdb_id(item.get("imdbID")),
                    rating=as_float(item.get("imdbRating")),
                )
            )
        if not episodes:
            return self._status(LookupStatus.NOT_FOUND, f"Geen afleveringen in seizoen {season}")
        return self._found(tuple(sorted(episodes, key=lambda e: e.number)))
