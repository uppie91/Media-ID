"""TVMaze-adapter (https://www.tvmaze.com/api). Controle en terugval voor series en seizoenen.

- Geen API-sleutel nodig.
- Limiet: 20 verzoeken per 10 seconden per IP-adres. Het minimale interval in ``app.py``
  (0,5 s) blijft daaronder; een HTTP 429 wordt door de HTTP-laag met wachttijd herhaald.
- De serie wordt bij voorkeur op ID gezocht (``/lookup/shows?imdb=`` of ``?thetvdb=``), zodat
  gelijknamige series geen fout kunnen veroorzaken. Zoeken op titel kan ook, maar alleen
  voor de keuzelijst.
- Elk seizoen heeft een eigen TVMaze-seizoen-ID (``/shows/{id}/seasons``).
- TVMaze kent geen seizoen 0: specials zijn losse afleveringen binnen een gewoon seizoen.
- Alleen de uitzendvolgorde; geen films.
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

BASE_URL = "https://api.tvmaze.com"


class TVMazeProvider(BaseProvider):
    name = ProviderName.TVMAZE

    def __init__(self, http: HttpClient):
        super().__init__(http)

    @property
    def configured(self) -> bool:
        return True  # geen sleutel nodig

    def _call(self, path: str, params: dict[str, Any] | None, cancel: CancelToken | None, not_found: str) -> Any:
        return self._get_json(f"{BASE_URL}{path}", params, cancel=cancel, not_found_message=not_found)

    def _ids(self, show: dict[str, Any]) -> ProviderIds:
        ext = show.get("externals") or {}
        return ProviderIds(imdb=normalize_imdb_id(ext.get("imdb")), tvdb=as_int(ext.get("thetvdb")), tvmaze=as_int(show.get("id")))

    def _show(self, ids: ProviderIds, cancel: CancelToken | None) -> dict[str, Any]:
        """Serie op ID: eerst TVMaze-ID, dan IMDb, dan TVDB. Nooit op titel."""
        if ids.tvmaze is not None:
            data = self._call(f"/shows/{ids.tvmaze}", None, cancel, f"TVMaze-serie {ids.tvmaze} niet gevonden")
        elif ids.imdb or ids.tvdb is not None:
            data = None
            for key, value in (("imdb", normalize_imdb_id(ids.imdb)), ("thetvdb", ids.tvdb)):
                if not value:
                    continue
                try:
                    data = self._call("/lookup/shows", {key: value}, cancel, f"Niet gevonden bij TVMaze via {key}={value}")
                    break
                except ProviderFailure as exc:
                    if exc.status is not LookupStatus.NOT_FOUND:
                        raise
            if data is None:
                raise ProviderFailure(LookupStatus.NOT_FOUND, "Serie niet gevonden bij TVMaze (op IMDb- en TVDB-ID)")
        else:
            raise ProviderFailure(LookupStatus.UNSUPPORTED, "TVMaze heeft een IMDb-, TVDB- of TVMaze-ID nodig")
        if not isinstance(data, dict) or as_int(data.get("id")) is None:
            raise TypeError("TVMaze-antwoord is geen serie")
        return data

    def _check_consistent(self, show: dict[str, Any], ids: ProviderIds) -> None:
        """Een lookup op IMDb moet een serie opleveren met dat IMDb-ID (en idem voor TVDB)."""
        found = self._ids(show)
        if ids.imdb and found.imdb and normalize_imdb_id(ids.imdb) != found.imdb and ids.tvmaze is None:
            raise ProviderFailure(LookupStatus.INVALID_RESPONSE, f"TVMaze gaf serie met IMDb {found.imdb}, gevraagd {ids.imdb}")

    def _series_record(self, show: dict[str, Any]) -> SeriesRecord:
        rating = (show.get("rating") or {}).get("average")
        return SeriesRecord(
            provider=self.name,
            title=as_text(show.get("name")) or "",
            year=parse_year(show.get("premiered")),
            ids=self._ids(show),
            overview=None,  # TVMaze-samenvatting is HTML; niet nodig voor identificatie
            genres=tuple(show.get("genres") or ()),
            rating=as_float(rating),
        )

    @guarded
    def check(self, *, cancel: CancelToken | None = None) -> LookupResult[str]:
        data = self._call("/shows/1", None, cancel, "TVMaze testserie niet gevonden")
        if not isinstance(data, dict) or "id" not in data:
            raise TypeError("TVMaze-antwoord is geen serie")
        return self._found("Bereikbaar (geen sleutel nodig)")

    @guarded
    def search(self, kind: MediaKind, title: str, year: int | None = None, *, cancel: CancelToken | None = None) -> LookupResult[tuple[Candidate, ...]]:
        if kind is not MediaKind.SERIES:
            return self._status(LookupStatus.UNSUPPORTED, "TVMaze kent alleen series")
        require(bool(title and title.strip()), "Titel is leeg")
        data = self._call("/search/shows", {"q": title.strip()}, cancel, "Niets gevonden bij TVMaze")
        if not isinstance(data, list):
            raise TypeError("TVMaze-zoekantwoord is geen lijst")
        candidates = []
        for item in data:
            show = item.get("show") or {}
            name = as_text(show.get("name"))
            if not name or as_int(show.get("id")) is None:
                continue
            show_year = parse_year(show.get("premiered"))
            if year and show_year and abs(show_year - year) > 1:
                continue
            candidates.append(Candidate(self.name, MediaKind.SERIES, name, show_year, self._ids(show)))
        if not candidates:
            return self._status(LookupStatus.NOT_FOUND, f"Geen series gevonden voor '{title}'" + (f" ({year})" if year else ""))
        return self._found(tuple(candidates))

    @guarded
    def get_movie(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[MovieRecord]:
        return self._status(LookupStatus.UNSUPPORTED, "TVMaze kent alleen series")

    @guarded
    def get_series(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[SeriesRecord]:
        show = self._show(ids, cancel)
        self._check_consistent(show, ids)
        return self._found(self._series_record(show))

    @guarded
    def get_seasons(self, ids: ProviderIds, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[SeasonRecord, ...]]:
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "TVMaze kent alleen de uitzendvolgorde")
        show = self._show(ids, cancel)
        self._check_consistent(show, ids)
        data = self._call(f"/shows/{show['id']}/seasons", None, cancel, "Geen seizoenen bij TVMaze")
        if not isinstance(data, list):
            raise TypeError("TVMaze-seizoenen zijn geen lijst")
        seasons = []
        for s in data:
            number = as_int(s.get("number"))
            if number is None:
                continue
            seasons.append(
                SeasonRecord(
                    provider=self.name,
                    number=number,
                    order=SeasonOrder.OFFICIAL,
                    provider_season_id=as_int(s.get("id")),
                    name=as_text(s.get("name")),
                    year=parse_year(s.get("premiereDate")),
                    episode_count=as_int(s.get("episodeOrder")),
                )
            )
        if not seasons:
            return self._status(LookupStatus.NOT_FOUND, "Geen seizoenen bij TVMaze")
        numbers = [s.number for s in seasons]
        duplicates = sorted({n for n in numbers if numbers.count(n) > 1})
        message = f"Let op: seizoennummer(s) {duplicates} komen meer dan eens voor" if duplicates else ""
        return self._found(tuple(sorted(seasons, key=lambda s: (s.number, s.provider_season_id or 0))), message)

    @guarded
    def get_specials(self, ids: ProviderIds, *, cancel: CancelToken | None = None) -> LookupResult[tuple[EpisodeRecord, ...]]:
        """Alle specials van een serie. TVMaze heeft geen seizoen 0: een special staat in het
        seizoen waarin hij is uitgezonden, zonder afleveringsnummer, met als type
        ``significant_special`` (hoort bij het verhaal) of ``insignificant_special`` (extra)."""
        show = self._show(ids, cancel)
        self._check_consistent(show, ids)
        data = self._call(f"/shows/{show['id']}/episodes", {"specials": 1}, cancel, "Geen afleveringen bij TVMaze")
        if not isinstance(data, list):
            raise TypeError("TVMaze-afleveringen zijn geen lijst")
        specials = tuple(
            EpisodeRecord(
                provider=self.name,
                season=0,
                number=0,  # TVMaze nummert specials niet
                title=as_text(e.get("name")),
                aired=as_text(e.get("airdate")),
                runtime_minutes=as_int(e.get("runtime")),
                provider_episode_id=as_int(e.get("id")),
                special_type=as_text(e.get("type")),
            )
            for e in data
            if str(e.get("type") or "").endswith("special")
        )
        if not specials:
            return self._status(LookupStatus.NOT_FOUND, "Geen specials bij TVMaze")
        return self._found(tuple(sorted(specials, key=lambda e: e.aired or "")))

    @guarded
    def get_episodes(self, ids: ProviderIds, season: int, order: SeasonOrder = SeasonOrder.OFFICIAL, *, cancel: CancelToken | None = None) -> LookupResult[tuple[EpisodeRecord, ...]]:
        require(season >= 0, "Seizoennummer moet 0 of hoger zijn")
        if season == 0:
            return self._status(LookupStatus.UNSUPPORTED, "TVMaze kent geen seizoen 0 (specials zitten in gewone seizoenen)")
        if order is not SeasonOrder.OFFICIAL:
            return self._status(LookupStatus.UNSUPPORTED, "TVMaze kent alleen de uitzendvolgorde")
        show = self._show(ids, cancel)
        self._check_consistent(show, ids)
        data = self._call(f"/shows/{show['id']}/episodes", None, cancel, "Geen afleveringen bij TVMaze")
        if not isinstance(data, list):
            raise TypeError("TVMaze-afleveringen zijn geen lijst")
        episodes = []
        for e in data:
            number = as_int(e.get("number"))
            if number is None or as_int(e.get("season")) != season:
                continue
            episodes.append(
                EpisodeRecord(
                    provider=self.name,
                    season=season,
                    number=number,
                    title=as_text(e.get("name")),
                    aired=as_text(e.get("airdate")),
                    runtime_minutes=as_int(e.get("runtime")),
                    provider_episode_id=as_int(e.get("id")),
                    rating=as_float((e.get("rating") or {}).get("average")),
                )
            )
        if not episodes:
            return self._status(LookupStatus.NOT_FOUND, f"Geen afleveringen in seizoen {season}")
        return self._found(tuple(sorted(episodes, key=lambda e: e.number)))
