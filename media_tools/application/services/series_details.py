"""Naamvoorstel voor een seizoensmap en de afleveringen erin (alleen-lezen).

Gebruikt dezelfde services als ``media-id scan afleveringen``: de serie (bovenliggende map) wordt
geïdentificeerd, daarna het seizoen en de afleveringen bij de providers, en elk videobestand wordt
aan een aflevering gekoppeld. Het resultaat is een lijst ``RenameOp`` voor hetzelfde generieke
hernoemmechanisme als bij films; uitvoeren voor series staat nog uit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from media_tools.application.services.episode_files import check_episode_files
from media_tools.application.services.episode_service import EpisodeLine, EpisodeService
from media_tools.application.services.folder_details import (
    FolderDetails,
    subtitle_suffix,
)
from media_tools.application.services.folder_identification import (
    ScanStatus,
    identify_folder,
)
from media_tools.application.services.identification_service import (
    IdentificationService,
)
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.rename import RenameOp, join, name_of, parent_of
from media_tools.application.services.season_service import SeasonService
from media_tools.domain.folder_names import FolderRole, ScannedFolder, parse_folder_name
from media_tools.domain.models import (
    CancelToken,
    LookupStatus,
    MediaKind,
    ProviderName,
    SeasonOrder,
)
from media_tools.domain.target_names import (
    episode_file_name,
    name_problems,
    season_folder_name,
    series_folder_name,
)


@dataclass(frozen=True)
class EpisodeProposal:
    video: str             # huidige bestandsnaam
    new: str | None        # voorgestelde naam; None = geen voorstel (zie remark)
    status: ScanStatus
    remark: str = ""
    subtitles: tuple[tuple[str, str], ...] = ()  # (huidige naam, nieuwe naam)
    imdb_from_series: bool = False  # geen eigen IMDb-ID: die van de serie gebruikt (besluit Jeroen 12-12-2026)

    @property
    def note(self) -> str:
        """Opmerking voor het detailpaneel."""
        parts = [self.remark] if self.new is None or self.status is not ScanStatus.OK else []
        if self.imdb_from_series:
            parts.append(IMDB_FROM_SERIES)
        return "; ".join(p for p in parts if p)


IMDB_FROM_SERIES = "IMDb-ID van de serie gebruikt (geen eigen ID gevonden)"


@dataclass(frozen=True)
class SeasonProposal:
    status: ScanStatus
    remark: str = ""
    series_title: str | None = None
    series_year: int | None = None
    series_imdb: str | None = None
    number: int | None = None
    season_year: int | None = None
    tvdb_season: int | None = None
    folder_name: str | None = None
    series_folder_name: str | None = None  # voorstel voor de hoofdmap van de serie
    episodes: tuple[EpisodeProposal, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def title(self) -> str | None:  # voor het detailpaneel (zelfde velden als bij films)
        return self.series_title


def _year(aired: str | None) -> int | None:
    return int(aired[:4]) if aired and aired[:4].isdigit() else None


def _episode(series_title: str, season: int, result, by_number: dict[int, EpisodeLine], by_tvdb: dict, video_stem_subs,
             series_imdb: str | None = None) -> EpisodeProposal:
    lines = [by_tvdb[t] for t in result.tvdb_ids if t in by_tvdb] or [by_number[n] for n in result.parsed.episodes if n in by_number]
    if result.status is ScanStatus.ERROR or not lines:
        return EpisodeProposal(result.name, None, result.status, result.remark or "geen aflevering gevonden")
    lines = sorted({ln.number: ln for ln in lines}.values(), key=lambda ln: ln.number)
    titles = [ln.title for ln in lines if ln.title]
    title = " + ".join(dict.fromkeys(titles)) or None
    first = lines[0]
    ext = os.path.splitext(result.name)[1]
    imdb = first.ids.get("imdb")
    from_series = imdb is None and series_imdb is not None
    new = episode_file_name(
        series_title, season, [ln.number for ln in lines], title, _year(first.aired),
        imdb or series_imdb, first.ids.get("tvdb"), ext, result.parsed.part, result.parsed.cut,
    )
    stem, new_stem = os.path.splitext(result.name)[0], os.path.splitext(new)[0]
    subs = tuple((sub, new_stem + suffix) for sub in video_stem_subs if (suffix := subtitle_suffix(sub, stem)) is not None)
    return EpisodeProposal(result.name, new, result.status, result.remark, subs, from_series)


def lookup_season(
    queries: MetadataQueryService, details: FolderDetails, order: SeasonOrder = SeasonOrder.OFFICIAL,
    cancel: CancelToken | None = None,
) -> SeasonProposal:
    if details.season_number is None:
        return SeasonProposal(ScanStatus.NOT_FOUND, "geen seizoennummer in de mapnaam")
    series_path = parent_of(details.path)
    series_name = name_of(series_path)
    folder = ScannedFolder(series_path, series_name, series_name, parse_folder_name(series_name), role=FolderRole.MEDIA)
    series = identify_folder(IdentificationService(queries), folder, cancel, kind=MediaKind.SERIES, use_ids=True)
    if not any((series.ids.tvdb, series.ids.tmdb, series.ids.imdb)):
        status = series.status if series.status in (ScanStatus.CHOICE, ScanStatus.ERROR) else ScanStatus.NOT_FOUND
        hint = "; kies eerst de juiste serie bij de seriemap" if status is ScanStatus.CHOICE else ""
        return SeasonProposal(status, f"serie '{series_name}': {series.remark or status.value}{hint}")
    number = details.season_number
    season = SeasonService(queries).season(series.ids, number, order, cancel)
    base = {"series_title": series.title, "series_year": series.year, "series_imdb": series.ids.imdb, "number": number}
    if season.status is not LookupStatus.FOUND or season.ambiguous:
        reason = "; ".join(season.warnings + season.notes) or season.status.value
        return SeasonProposal(ScanStatus.NOT_FOUND if not season.ambiguous else ScanStatus.CHOICE,
                              f"seizoen {number} niet eenduidig gevonden: {reason}", **base)
    episodes = EpisodeService(queries).episodes(season, cancel)
    tvdb_season = season.ids.get(ProviderName.TVDB)
    season_year = episodes.year or series.year
    folder_name = season_folder_name(series.title, number, season_year, series.ids.imdb, tvdb_season)
    series_name_new = series_folder_name(series.title, series.year, series.ids.imdb)
    provider = "tvdb" if ProviderName.TVDB in season.ids else next((p.value for p in season.ids), "provider")
    results, cov = check_episode_files(
        [(v, join(details.path, v)) for v in details.video_files], list(details.subtitle_files), number,
        episodes.lines, series.ids.imdb, provider, episodes.extras,
    )
    lines = tuple(episodes.lines) + tuple(episodes.extras)
    by_number = {ln.number: ln for ln in lines}
    by_tvdb = {ln.ids.get("tvdb"): ln for ln in lines if ln.ids.get("tvdb")}
    proposals = tuple(_episode(series.title, number, r, by_number, by_tvdb, details.subtitle_files, series.ids.imdb)
                      for r in results)
    notes: list[str] = []
    borrowed = sum(1 for p in proposals if p.imdb_from_series)
    if borrowed:
        notes.append(f"{borrowed} {'aflevering' if borrowed == 1 else 'afleveringen'} zonder eigen IMDb-ID: IMDb-ID van de serie gebruikt")
    if tvdb_season is None:
        notes.append("geen TVDB-seizoen-ID gevonden")
    if cov.missing:
        notes.append(f"{len(cov.missing)} {'aflevering ontbreekt' if len(cov.missing) == 1 else 'afleveringen ontbreken'} in de map")
    without = sum(1 for p in proposals if p.new is None)
    if without:
        notes.append(f"{without} {'bestand' if without == 1 else 'bestanden'} zonder voorstel")
    status = ScanStatus.OK if not without and tvdb_season is not None else ScanStatus.CHECK
    return SeasonProposal(status, cov.summary(), **base, season_year=season_year,
                          tvdb_season=tvdb_season, folder_name=folder_name, series_folder_name=series_name_new,
                          episodes=proposals, notes=tuple(notes))


def season_rename_ops(details: FolderDetails, proposal: SeasonProposal) -> tuple[list[RenameOp], list[str]]:
    """Afleveringen en hun ondertitels eerst, daarna de seizoensmap. Zelfde vorm als bij films."""
    ops: list[RenameOp] = []
    notes = list(proposal.notes)
    for ep in proposal.episodes:
        if ep.new is None:
            notes.append(f"'{ep.video}': {ep.remark}")
            continue
        ops.append(RenameOp("aflevering", join(details.path, ep.video), join(details.path, ep.new)))
        for old, new in ep.subtitles:
            ops.append(RenameOp("ondertitel", join(details.path, old), join(details.path, new)))
    if proposal.folder_name:
        ops.append(RenameOp("seizoen", details.path, join(parent_of(details.path), proposal.folder_name)))
    return ops, notes


def series_folder_block(details: FolderDetails, proposal: SeasonProposal) -> str | None:
    """Een seizoen en zijn afleveringen mogen pas hernoemd worden als de hoofdmap van de serie in orde
    is (besluit Jeroen 12-12-2026). ``None`` = in orde; anders de reden."""
    current = name_of(parent_of(details.path))
    wanted = proposal.series_folder_name
    if not wanted:
        return "seriemap niet te controleren (serie niet gevonden)"
    if current != wanted:
        return f"seriemap niet in orde: hernoem eerst de seriemap '{current}' naar '{wanted}'"
    if name_problems(current):
        return "seriemap niet volledig: " + ", ".join(name_problems(current))
    return None
