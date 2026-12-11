"""TVDB-adapter (API v4). Primair voor serie-, seizoen- en afleveringsstructuur.

- Inloggen met API-sleutel (en optionele PIN) levert een token; bij een verlopen token
  (HTTP 401) wordt precies één keer opnieuw ingelogd.
- Seizoensvolgorden: ``official`` (uitzendvolgorde), ``dvd`` en ``absolute``.
- Films worden in deze mijlpaal niet via TVDB opgevraagd (``UNSUPPORTED``).
"""

from __future__ import annotations

import threading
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
    as_int,
    as_text,
    guarded,
    require,
)

BASE_URL = "https://api4.thetvdb.com/v4"
MAX_EPISODE_PAGES = 50


def _imdb_from_remote_ids(items: Any) -> str | None:
    for item in items or []:
        source = str(item.get("sourceName") or "").lower()
        if source == "imdb" or str(item.get("id", "")).startswith("tt"):
            imdb = normalize_imdb_id(item.get("id"))
            if imdb:
                return imdb
    return None


class TVDBProvider(BaseProvider):
    name = ProviderName.TVDB

    def __init__(self, http: HttpClient, *, api_key: str | None = None, pin: str | None = None):
        super().__init__(http)
        self._api_key = api_key
        self._pin = pin
        self._token: str | None = None
        self._token_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    # --- authenticatie ------------------------------------------------------------

    def _login(self, cancel: CancelToken | None) -> str:
        body: dict[str, str] = {"apikey": self._api_key or ""}
        if self._pin:
            body["pin"] = self._pin
        response = self._send(HttpRequest("POST", f"{BASE_URL}/login", json_body=body, headers={"Accept": "application/json"}), cancel)
        if response.status in (400, 401, 403):
            raise ProviderFailure(LookupStatus.AUTH_FAILED, "tvdb: inloggen geweigerd (controleer sleutel en PIN)")
        data = self._interpret(response, "Login-endpoint niet gevonden")
        token = data["data"]["token"]
        if not token:
            raise ValueError("leeg token")
        return token

    def _get_token(self, cancel: CancelToken | None, *, renew: bool = False) -> str:
        with self._token_lock:
            if renew or not self._token:
                self._token = self._login(cancel)
            return self._token

    def _call(self, path: str, params: dict[str, Any] | None = None, cancel: CancelToken | None = None, not_found: str = "Niet gevonden") -> Any:
        token = self._get_token(cancel)
        for renewed in (False, True):
            headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
            response = self._send(HttpRequest("GET", f"{BASE_URL}{path}", params or {}, headers), cancel)
            if response.status == 401 and not renewed:
                token = self._get_token(cancel, renew=True)
                continue
            return self._interpret(response, not_found)
        raise AssertionError("onbereikbaar")  # pragma: no cover

    def _series_id(self, ids: ProviderIds, cancel: CancelToken | None) -> int:
        if ids.tvdb is not None:
            return ids.tvdb
        imdb = normalize_imdb_id(ids.imdb)
        if imdb:
            data = self._call(f"/search/remoteid/{imdb}", cancel=cancel, not_found=f"Geen serie bij TVDB voor {imdb}")
            for item in data.get("data") or []:
                series = item.get("series") if isinstance(item, dict) else None
                if series and series.get("id"):
                    return int(series["id"])
            raise ProviderFailure(LookupStatus.NOT_FOUND, f"Geen serie bij TVDB voor {imdb}")
        if ids.imdb is not None:
            raise ProviderFailure(LookupStatus.INVALID_INPUT, f"Ongeldig IMDb-ID: {ids.imdb}")
        raise ProviderFailure(LookupStatus.INVALID_INPUT, "Geef een TVDB-ID of IMDb-ID op")

    def _series_extended(self, ids: ProviderIds, cancel: CancelToken | None) -> dict[str, Any]:
        series_id = self._series_id(ids, cancel)
        return self._call(f"/series/{series_id}/extended", {"short": "true"}, cancel, f"Serie {series_id} niet gevonden bij TVDB")["data"]

    # --- contract -----------------------------------------------------------------

    @guarded
    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        self._get_token(cancel, renew=True)
        return self._found("Inloggen gelukt")

    @guarded
    def search(self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None) -> LookupResult[tuple[Candidate, ...]]:
        if kind is not MediaKind.SERIES:
            return self._status(LookupStatus.UNSUPPORTED, "TVDB wordt alleen voor series gebruikt")
        require(bool(title and title.strip()), "Titel is leeg")
        params: dict[str, Any] = {"query": title.strip(), "type": "series"}
        if year:
            params["year"] = year
        data = self._call("/search", params, cancel)
        candidates = []
        for item in data.get("data") or []:
            tvdb_id = as_int(item.get("tvdb_id") or item.get("id"))
            if tvdb_id is None:
                continue
            candidates.append(
                Candidate(
                    provider=self.name,
                    kind=kind,
                    title=item.get("name") or item.get("title") or "",
                    year=parse_year(item.get("year") or item.get("first_air_time")),
                    ids=ProviderIds(imdb=_imdb_from_remote_ids(item.get("remote_ids")), tvdb=tvdb_id),
                    overview=as_text(item.get("overview")),
                )
            )
        if not candidates:
            return self._status(LookupStatus.NOT_FOUND, f"Geen resultaten voor '{title}'")
        return self._found(tuple(candidates))

    @guarded
    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[MovieRecord]:
        return self._status(LookupStatus.UNSUPPORTED, "TVDB wordt alleen voor series gebruikt")

    @guarded
    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[SeriesRecord]:
        data = self._series_extended(ids, cancel)
        official = {
            int(s["number"])
            for s in data.get("seasons") or []
            if str((s.get("type") or {}).get("type", "")).lower() == "official" and (as_int(s.get("number")) or 0) > 0
        }  # specials (seizoen 0) tellen niet mee, net als bij TMDb
        return self._found(
            SeriesRecord(
                provider=self.name,
                title=data["name"],
                year=parse_year(data.get("year") or data.get("firstAired")),
                ids=ProviderIds(imdb=_imdb_from_remote_ids(data.get("remoteIds")), tvdb=int(data["id"])),
                overview=as_text(data.get("overview")),
                genres=tuple(g["name"] for g in data.get("genres") or []),
                season_count=len(official) or None,
            )
        )

    @guarded
    def get_seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[SeasonRecord, ...]]:
        data = self._series_extended(ids, cancel)
        seasons = []
        for s in data.get("seasons") or []:
            season_type = str((s.get("type") or {}).get("type", "")).lower()
            number = as_int(s.get("number"))
            if season_type != order.value or number is None:
                continue
            seasons.append(
                SeasonRecord(
                    provider=self.name,
                    number=number,
                    order=order,
                    provider_season_id=as_int(s.get("id")),
                    name=as_text(s.get("name")),
                    year=parse_year(s.get("year")),
                )
            )
        if not seasons:
            return self._status(LookupStatus.NOT_FOUND, f"Geen seizoenen in volgorde '{order.value}'")
        numbers = [s.number for s in seasons]
        duplicates = sorted({n for n in numbers if numbers.count(n) > 1})
        message = f"Let op: seizoennummer(s) {duplicates} komen meer dan eens voor" if duplicates else ""
        return self._found(tuple(sorted(seasons, key=lambda s: (s.number, s.provider_season_id or 0))), message)

    @guarded
    def get_episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[EpisodeRecord, ...]]:
        require(season >= 0, "Seizoennummer moet 0 of hoger zijn")
        series_id = self._series_id(ids, cancel)
        episodes: list[EpisodeRecord] = []
        for page in range(MAX_EPISODE_PAGES):
            data = self._call(
                f"/series/{series_id}/episodes/{order.value}",
                {"season": season, "page": page},
                cancel,
                f"Serie {series_id} niet gevonden bij TVDB",
            )
            for e in (data.get("data") or {}).get("episodes") or []:
                number = as_int(e.get("number"))
                if number is None or as_int(e.get("seasonNumber")) != season:
                    continue
                episodes.append(
                    EpisodeRecord(
                        provider=self.name,
                        season=season,
                        number=number,
                        title=as_text(e.get("name")),
                        aired=as_text(e.get("aired")),
                        overview=as_text(e.get("overview")),
                        runtime_minutes=as_int(e.get("runtime")),
                        provider_episode_id=as_int(e.get("id")),
                        airs_before_season=as_int(e.get("airsBeforeSeason")),
                        airs_before_episode=as_int(e.get("airsBeforeEpisode")),
                        airs_after_season=as_int(e.get("airsAfterSeason")),
                        is_movie=bool(e["isMovie"]) if e.get("isMovie") is not None else None,
                    )
                )
            if not (data.get("links") or {}).get("next"):
                break
        else:
            return self._status(LookupStatus.INVALID_RESPONSE, f"Meer dan {MAX_EPISODE_PAGES} pagina's afleveringen; afgebroken")
        if not episodes:
            return self._status(LookupStatus.NOT_FOUND, f"Geen afleveringen in seizoen {season} ({order.value})")
        return self._found(tuple(sorted(episodes, key=lambda e: e.number)))
