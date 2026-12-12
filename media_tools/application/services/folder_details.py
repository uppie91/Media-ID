"""Details van één aangeklikte map in de GUI: wat is het, klopt de naam, en welk naamvoorstel past.

Alleen-lezen. Het hernoemplan (``rename_plan``) beschrijft alleen wat er zou veranderen; uitvoeren
komt in een latere stap.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum

from media_tools.application.services.folder_identification import (
    FolderResult,
    ScanStatus,
    identify_folder,
)
from media_tools.application.services.identification_service import (
    Identification,
    IdentificationService,
    matches_title,
)
from media_tools.application.services.rename import RenameOp, join, parent_of
from media_tools.domain.folder_names import (
    DEFAULT_SUBTITLE_EXTS,
    DEFAULT_VIDEO_EXTS,
    FolderRole,
    ScannedFolder,
    is_extras_folder,
    parse_folder_name,
    season_number_from_folder,
)
from media_tools.domain.models import CancelToken, Candidate, MediaKind
from media_tools.domain.target_names import (
    episode_name_complete,
    movie_file_name,
    movie_folder_name,
    name_problems,
    season_name_problems,
    series_folder_name,
    video_stem_for_folder,
)

DISC_FOLDERS = {"bdmv", "video_ts"}
_SIMPLE_SUFFIX = re.compile(r"^(?:[-_.](?!(?:18|19|20)\d{2}(?:$|[-_.]))[a-z0-9]+)+$", re.IGNORECASE)
IGNORED_FILES = {"desktop.ini", "thumbs.db"}  # systeembestanden van Windows: nooit hernoemen
RELATED_LIMIT = 8  # zoals de CLI: van vervolgdelen/ondertitels alleen de bekendste


class FolderType(str, Enum):
    MOVIE = "film"
    SERIES = "serie"
    SEASON = "seizoen"
    GROUP = "groep"  # hoofdmap, genre of collectie


@dataclass(frozen=True)
class FolderDetails:
    library: str  # 'films', '3d' of 'series'
    name: str
    path: str
    type: FolderType
    video_files: tuple[str, ...] = ()  # namen van videobestanden direct in de map
    subtitle_files: tuple[str, ...] = ()  # namen van ondertitelbestanden direct in de map
    problems: tuple[str, ...] = ()  # wat er aan de mapnaam ontbreekt; leeg = volledig
    season_number: int | None = None  # seizoensmap: nummer uit de mapnaam (0 = specials)
    other_files: tuple[str, ...] = ()  # overige bestanden (bijv. .nfo, -poster.jpg) direct in de map

    @property
    def can_propose(self) -> bool:
        return self.type in (FolderType.MOVIE, FolderType.SERIES, FolderType.SEASON)

    @property
    def media_kind(self) -> MediaKind:
        return MediaKind.SERIES if self.type is FolderType.SERIES else MediaKind.MOVIE

    @property
    def complete(self) -> bool:
        return not self.problems


class _Entry:
    name: str
    path: str
    is_dir: bool


ListDir = Callable[[str], Iterable[_Entry]]


def inspect_folder(
    library: str, name: str, path: str, depth: int, listdir: ListDir, video_exts: Iterable[str] = DEFAULT_VIDEO_EXTS,
    subtitle_exts: Iterable[str] = DEFAULT_SUBTITLE_EXTS,
) -> FolderDetails:
    """Bepaal wat de map is. Leest alleen de namen direct in de map (kan OSError geven)."""
    if depth == 0:
        return FolderDetails(library, name, path, FolderType.GROUP)
    if library == "series" and depth == 1:
        return FolderDetails(library, name, path, FolderType.SERIES, problems=tuple(name_problems(name)))
    if library == "series" and (depth > 2 or is_extras_folder(name)):
        return FolderDetails(library, name, path, FolderType.GROUP)
    exts = {e.casefold() for e in video_exts}
    entries = list(listdir(path))
    videos = tuple(sorted((e.name for e in entries if not e.is_dir and os.path.splitext(e.name)[1].casefold() in exts), key=str.casefold))
    subs_exts = {e.casefold() for e in subtitle_exts}
    subtitles = tuple(sorted((e.name for e in entries if not e.is_dir and os.path.splitext(e.name)[1].casefold() in subs_exts), key=str.casefold))
    if library == "series":
        number = season_number_from_folder(name)
        problems = season_name_problems(name)
        if number is None:
            problems = ["geen seizoennummer in de mapnaam", *problems]
        incomplete = sum(1 for v in videos if not episode_name_complete(v))
        if incomplete:
            problems.append(f"{incomplete} {'afleveringsnaam' if incomplete == 1 else 'afleveringsnamen'} niet volledig")
        return FolderDetails(library, name, path, FolderType.SEASON, videos, subtitles, tuple(problems), number)
    disc = any(e.is_dir and e.name.casefold() in DISC_FOLDERS for e in entries)
    if not videos and not disc:
        return FolderDetails(library, name, path, FolderType.GROUP)
    known = set(videos) | set(subtitles)
    others = tuple(sorted((e.name for e in entries if not e.is_dir and e.name not in known
                           and not e.name.startswith(".") and e.name.casefold() not in IGNORED_FILES), key=str.casefold))
    problems = name_problems(name) + media_problems(name, videos, three_d=library == "3d")
    return FolderDetails(library, name, path, FolderType.MOVIE, videos, subtitles, tuple(problems), other_files=others)


def media_problems(folder_name: str, videos: tuple[str, ...], three_d: bool = False) -> list[str]:
    """Het videobestand hoort net zo te heten als de map (plus extensie); bij 3D met '3D' achter de titel."""
    if len(videos) == 1 and os.path.splitext(videos[0])[0] != video_stem_for_folder(folder_name, three_d):
        return ["mediabestand heet anders dan de map"]
    if len(videos) > 1:
        return [f"{len(videos)} videobestanden in de map"]
    return []


@dataclass(frozen=True)
class Proposal:
    status: ScanStatus
    title: str | None = None
    year: int | None = None
    imdb: str | None = None
    remark: str = ""
    identification: Identification | None = None

    @property
    def needs_choice(self) -> bool:
        return self.status is ScanStatus.CHOICE


def _proposal(result: FolderResult) -> Proposal:
    return Proposal(result.status, result.title, result.year, result.ids.imdb, result.remark, result.identification)


def lookup(ident: IdentificationService, details: FolderDetails, cancel: CancelToken | None = None) -> Proposal:
    """Zoek de map op bij de providers (zoals ``media-id scan``). Bij twijfel: status KEUZE."""
    folder = ScannedFolder(details.path, details.name, details.name, parse_folder_name(details.name), role=FolderRole.MEDIA)
    series = details.type is FolderType.SERIES
    result = identify_folder(
        ident, folder, cancel, three_d=details.library == "3d", kind=details.media_kind, use_ids=series,
    )
    return _proposal(result)


def choice_list(ident: IdentificationService, identification: Identification, cancel: CancelToken | None = None) -> tuple[Candidate, ...]:
    """Kandidaten voor de keuzelijst, met jaartal en IMDb-ID: eerst gelijke titels (op jaar), dan de
    bekendste vervolgdelen en ondertitels."""
    options = ident.all_options(identification) or identification.options
    title = identification.title

    def by_year(cands):
        return sorted(cands, key=lambda c: (c.year is None, c.year or 0))

    exact = [c for c in options if matches_title(c, title)]
    related = [c for c in options if c not in exact][:RELATED_LIMIT]
    return ident.candidate_ids(identification.kind, tuple(by_year(exact) + by_year(related)), cancel)


def confirm(
    ident: IdentificationService, identification: Identification, candidate: Candidate, cancel: CancelToken | None = None,
) -> Proposal:
    """Maak het voorstel af met de kandidaat die de gebruiker koos."""
    result = ident.confirm(identification.kind, candidate, identification.title, identification.year, identification.searches, cancel)
    remark = "gekozen uit keuzelijst"
    if result.ids.imdb is None:
        remark += "; geen IMDb-ID gevonden"
    title = result.chosen.title if result.chosen else candidate.title
    year = result.chosen.year if result.chosen else candidate.year
    return Proposal(ScanStatus.OK, title, year, result.ids.imdb, remark, result)


def proposed_name(details: FolderDetails, title: str, year: int | None, imdb: str | None) -> str:
    if details.type is FolderType.SERIES:
        return series_folder_name(title, year, imdb)
    return movie_folder_name(title, year, imdb)


@dataclass(frozen=True)
class RenameStep:
    what: str  # 'map' of 'bestand'
    old: str
    new: str

    @property
    def changes(self) -> bool:
        return self.old != self.new


@dataclass(frozen=True)
class RenamePlan:
    steps: tuple[RenameStep, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def has_changes(self) -> bool:
        return any(s.changes for s in self.steps)


def subtitle_suffix(subtitle: str, video_stem: str) -> str | None:
    """Wat er na de videonaam komt: 'Film.nl.forced.srt' bij video 'Film' -> '.nl.forced.srt'.
    ``None`` als de ondertitel niet met de videonaam begint."""
    stem, ext = os.path.splitext(subtitle)
    if not stem.casefold().startswith(video_stem.casefold()):
        return None
    rest = stem[len(video_stem):]
    if rest and not rest.startswith("."):
        return None
    return rest + ext.lower()


def companion_suffix(name: str, stem: str) -> str | None:
    """Wat er na ``stem`` komt: 'Film-poster.JPG' bij 'Film' -> '-poster.jpg', 'Film.nfo' -> '.nfo'.
    ``None`` als de naam niet met ``stem`` begint of er daarna meer dan een eenvoudig achtervoegsel
    volgt (geen spaties, haakjes of jaartal: dan hoort het bestand waarschijnlijk niet bij de video)."""
    if not stem or not name.casefold().startswith(stem.casefold()):
        return None
    rest = name[len(stem):]
    dot = rest.rfind(".")
    if dot < 0:
        return None
    base, ext = rest[:dot], rest[dot:]
    if len(ext) < 2 or base and not _SIMPLE_SUFFIX.match(base):
        return None
    return base + ext.lower()


def rename_plan(details: FolderDetails, title: str, year: int | None, imdb: str | None) -> RenamePlan:
    """Wat er zou worden hernoemd: de map en, bij films/3D, het videobestand. Voert niets uit."""
    steps = [RenameStep("map", details.name, proposed_name(details, title, year, imdb))]
    notes: list[str] = []
    if details.type is FolderType.MOVIE:
        if len(details.video_files) == 1:
            video = details.video_files[0]
            ext = os.path.splitext(video)[1]
            new_video = movie_file_name(title, year, imdb, ext, three_d=details.library == "3d")
            steps.append(RenameStep("bestand", video, new_video))
            new_stem = os.path.splitext(new_video)[0]
            video_stem = os.path.splitext(video)[0]
            for sub in details.subtitle_files:
                suffix = subtitle_suffix(sub, video_stem)
                if suffix is None:
                    notes.append(f"ondertitel '{sub}' hoort niet bij het videobestand: blijft ongewijzigd")
                    continue
                steps.append(RenameStep("ondertitel", sub, new_stem + suffix))
            for other in details.other_files:
                # bijbestanden van de mediaplayer: 'Film.nfo', 'Film-poster.jpg' (ook als ze de mapnaam volgen)
                stems = sorted({video_stem, details.name}, key=len, reverse=True)
                suffix = next((x for x in (companion_suffix(other, st) for st in stems) if x is not None), None)
                if suffix is None:
                    notes.append(f"'{other}' hoort niet bij het videobestand: blijft ongewijzigd")
                    continue
                steps.append(RenameStep("bijbestand", other, new_stem + suffix))
        elif len(details.video_files) > 1:
            notes.append(f"{len(details.video_files)} videobestanden in de map: die worden niet automatisch hernoemd")
        else:
            notes.append("geen los videobestand (bijv. BDMV/VIDEO_TS): alleen de map")
    if imdb is None:
        notes.append("geen IMDb-ID: de naam is nog niet volledig")
    return RenamePlan(tuple(steps), tuple(notes))


def rename_ops(details: FolderDetails, plan: RenamePlan, skip: Iterable[int] = ()) -> list[RenameOp]:
    """De stappen als volledige paden: eerst de bestanden in de map, daarna de map zelf.
    ``skip``: indexen in ``plan.steps`` die de gebruiker heeft uitgevinkt."""
    skipped = set(skip)
    parent = parent_of(details.path)
    files, folders = [], []
    for index, step in enumerate(plan.steps):
        if step.what == "map":
            op = RenameOp(step.what, details.path, join(parent, step.new), index not in skipped)
            folders.append(op)
        else:
            files.append(RenameOp(step.what, join(details.path, step.old), join(details.path, step.new), index not in skipped))
    return files + folders
