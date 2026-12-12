"""Mediamappen doorlopen. Alleen-lezen: er wordt niets hernoemd, aangemaakt of geschreven.

Alleen namen worden gelezen (``os.scandir``), nooit de inhoud van bestanden. Werkt ook met
UNC-paden zoals ``\\\\RASNAS\\Films-on-RasNas12`` op Windows. Eén mechanisme voor films, 3D en series:

* Een map met direct een videobestand (of een ``BDMV``/``VIDEO_TS``-map) is een **mediamap**
  (een film, of bij series een seizoen). Daaronder wordt niet verder gekeken (Subs, Extras).
* Elke andere map is een **groeperingsmap** (genre, collectie, serie) en wordt doorzocht,
  tot ``max_depth`` niveaus diep. Een map met een jaarbereik zoals ``Action (1983 - 2026)`` is
  altijd een groeperingsmap; video's daarin gelden als losse bestanden.
* Losse videobestanden in het scanpad of in een groeperingsmap worden apart gemeld.
* Een map zonder video, ook niet in submappen, is **leeg**.

Groeperingsmappen worden ná hun inhoud gegeven, zodat de aanroeper het jaarbereik kan controleren.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from media_tools.domain.folder_names import DEFAULT_SUBTITLE_EXTS, DEFAULT_VIDEO_EXTS, FolderRole, ScannedFolder, parse_folder_name
from media_tools.domain.models import CancelToken

DISC_FOLDERS = {"bdmv", "video_ts"}
SKIP_PREFIXES = (".", "@", "#", "$", "~")
SKIP_NAMES = {"system volume information", "recycle.bin", "lost+found"}
DEFAULT_DEPTH = 6


@dataclass(frozen=True)
class Entry:
    name: str
    path: str
    is_dir: bool


def _skip(name: str) -> bool:
    return name.startswith(SKIP_PREFIXES) or name.lower() in SKIP_NAMES


def list_entries(path: str) -> list[Entry]:
    """Mappen en bestanden direct onder ``path``, zonder verborgen/systeemmappen. Kan OSError geven."""
    with os.scandir(path) as entries:
        found = [Entry(e.name, e.path, e.is_dir(follow_symlinks=False)) for e in entries if not _skip(e.name)]
    return sorted(found, key=lambda e: e.name.casefold())


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].casefold()


@dataclass(frozen=True)
class _Ctx:
    max_depth: int
    cancel: CancelToken | None
    listdir: Callable[[str], list[Entry]]
    video: frozenset[str]
    subtitle: frozenset[str]

    def is_video(self, name: str) -> bool:
        return _ext(name) in self.video


def scan_media(
    root: str,
    max_depth: int = DEFAULT_DEPTH,
    cancel: CancelToken | None = None,
    listdir: Callable[[str], list[Entry]] = list_entries,
    video_exts: tuple[str, ...] = DEFAULT_VIDEO_EXTS,
    subtitle_exts: tuple[str, ...] = DEFAULT_SUBTITLE_EXTS,
) -> Iterator[ScannedFolder]:
    """Geef alle mediamappen, losse bestanden, lege mappen en groeperingsmappen onder ``root``.

    ``video_exts`` bepalen of een map een film-/seizoensmap is; ``subtitle_exts`` worden alleen geteld."""
    ctx = _Ctx(max_depth, cancel, listdir, frozenset(e.casefold() for e in video_exts), frozenset(e.casefold() for e in subtitle_exts))
    label = os.path.basename(root.rstrip("\\/")) or root
    try:
        entries = listdir(root)
    except OSError as exc:
        yield ScannedFolder(root, label, "", error=_reason(exc), role=FolderRole.ERROR)
        return
    yield from _group_content(entries, "", 1, ctx)


def _join(prefix: str, name: str) -> str:
    return f"{prefix}{os.sep}{name}" if prefix else name


def _group_content(entries, prefix, depth, ctx: _Ctx) -> Iterator[ScannedFolder]:
    """Inhoud van het scanpad of van een groeperingsmap."""
    for entry in entries:
        if ctx.cancel is not None and ctx.cancel.cancelled:
            return
        relative = _join(prefix, entry.name)
        if not entry.is_dir:
            if ctx.is_video(entry.name):
                stem = os.path.splitext(entry.name)[0]
                yield ScannedFolder(entry.path, entry.name, relative, parse_folder_name(stem), role=FolderRole.FILE)
            continue
        yield from _folder(entry, relative, depth, ctx)


def _folder(entry: Entry, relative, depth, ctx: _Ctx) -> Iterator[ScannedFolder]:
    parsed = parse_folder_name(entry.name)
    try:
        children = ctx.listdir(entry.path)
    except OSError as exc:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, error=_reason(exc), role=FolderRole.ERROR)
        return
    videos = sum(1 for c in children if not c.is_dir and ctx.is_video(c.name))
    subtitles = sum(1 for c in children if not c.is_dir and _ext(c.name) in ctx.subtitle)
    disc = any(c.is_dir and c.name.casefold() in DISC_FOLDERS for c in children)
    if (videos or disc) and parsed.year_range is None:
        yield ScannedFolder(
            entry.path, entry.name, relative, parsed, role=FolderRole.MEDIA, videos=videos, subtitles=subtitles,
            video_names=tuple(c.name for c in children if not c.is_dir and ctx.is_video(c.name)),
            subtitle_names=tuple(c.name for c in children if not c.is_dir and _ext(c.name) in ctx.subtitle),
        )
        return
    if not any(c.is_dir for c in children) and not videos:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, role=FolderRole.EMPTY, subtitles=subtitles,
                            other_exts=_other_exts(children))
        return
    if depth >= ctx.max_depth:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, error=f"dieper dan {ctx.max_depth} niveaus, niet verder gezocht",
                            role=FolderRole.ERROR)
        return
    content = list(_group_content(children, relative, depth + 1, ctx))
    if not any(c.role in (FolderRole.MEDIA, FolderRole.FILE, FolderRole.ERROR) for c in content):
        # alleen (lege) submappen zonder video: meld de map één keer als leeg
        yield ScannedFolder(entry.path, entry.name, relative, parsed, role=FolderRole.EMPTY)
        return
    yield from content
    yield ScannedFolder(entry.path, entry.name, relative, parsed, role=FolderRole.GROUP)


def _reason(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "geen toegang"
    if isinstance(exc, FileNotFoundError):
        return "pad bestaat niet of is niet bereikbaar"
    return exc.strerror or exc.__class__.__name__


def _other_exts(children: list[Entry]) -> tuple[str, ...]:
    """'.nfo x2', '.part' ...: wat er in een map zonder video wel staat."""
    counts: dict[str, int] = {}
    for c in children:
        if not c.is_dir:
            ext = _ext(c.name) or "(geen extensie)"
            counts[ext] = counts.get(ext, 0) + 1
    return tuple(f"{e} x{n}" if n > 1 else e for e, n in sorted(counts.items()))


def list_media_files(
    folder: str,
    video_exts: tuple[str, ...] = DEFAULT_VIDEO_EXTS,
    subtitle_exts: tuple[str, ...] = DEFAULT_SUBTITLE_EXTS,
    depth: int = 1,
    listdir: Callable[[str], list[Entry]] = list_entries,
) -> tuple[list[Entry], list[Entry]]:
    """Video- en ondertitelbestanden in ``folder`` en (``depth``) submappen daaronder. Alleen namen.
    Geeft (video's, ondertitels); een onleesbare submap wordt overgeslagen, een onleesbare ``folder`` geeft OSError."""
    video = {e.casefold() for e in video_exts}
    subtitle = {e.casefold() for e in subtitle_exts}
    videos: list[Entry] = []
    subtitles: list[Entry] = []

    def walk(path: str, level: int, required: bool) -> None:
        try:
            entries = listdir(path)
        except OSError:
            if required:
                raise
            return
        for e in entries:
            if e.is_dir:
                if level < depth:
                    walk(e.path, level + 1, False)
            elif _ext(e.name) in video:
                videos.append(e)
            elif _ext(e.name) in subtitle:
                subtitles.append(e)

    walk(folder, 0, True)
    return videos, subtitles


def find_series_folders(
    roots: tuple[str, ...] | list[str],
    term: str,
    max_depth: int = 3,
    listdir: Callable[[str], list[Entry]] = list_entries,
) -> list[Entry]:
    """Seriemappen onder ``roots`` waarvan de naam ``term`` bevat (zonder hoofdletters/accenten/leestekens).

    Alleen mapnamen. Er wordt alleen afgedaald in mappen zonder jaartal of met een jaarbereik
    (genre-/groeperingsmappen); een map met een jaartal die niet past, is een andere serie."""
    from media_tools.domain.folder_names import season_number_from_folder
    from media_tools.domain.titles import normalize_title

    wanted = normalize_title(term)
    found: list[Entry] = []

    def walk(path: str, depth: int) -> None:
        try:
            entries = listdir(path)
        except OSError:
            return
        for e in entries:
            if not e.is_dir or season_number_from_folder(e.name) is not None and depth > 1:
                continue
            if wanted and wanted in normalize_title(e.name):
                found.append(e)
                continue
            parsed = parse_folder_name(e.name)
            if depth < max_depth and (parsed.year is None or parsed.year_range is not None):
                walk(e.path, depth + 1)

    for root in roots:
        walk(root, 1)
    return sorted(found, key=lambda e: e.name.casefold())


def season_folders(series_path: str, listdir: Callable[[str], list[Entry]] = list_entries) -> list[tuple[int, Entry]]:
    """(seizoennummer, map) van de seizoensmappen direct onder een seriemap, op nummer gesorteerd."""
    from media_tools.domain.folder_names import season_number_from_folder

    out = []
    for e in listdir(series_path):
        if e.is_dir and (n := season_number_from_folder(e.name)) is not None:
            out.append((n, e))
    return sorted(out, key=lambda item: (item[0], item[1].name.casefold()))
