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

from media_tools.domain.folder_names import FolderRole, ScannedFolder, parse_folder_name
from media_tools.domain.models import CancelToken

VIDEO_EXTENSIONS = frozenset(
    ".mkv .mk3d .mp4 .m4v .avi .mov .wmv .mpg .mpeg .ts .m2ts .mts .vob .iso .webm .flv .ogv .divx .xvid .3gp".split()
)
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


def is_video(name: str) -> bool:
    return os.path.splitext(name)[1].casefold() in VIDEO_EXTENSIONS


def scan_media(
    root: str,
    max_depth: int = DEFAULT_DEPTH,
    cancel: CancelToken | None = None,
    listdir: Callable[[str], list[Entry]] = list_entries,
) -> Iterator[ScannedFolder]:
    """Geef alle mediamappen, losse bestanden, lege mappen en groeperingsmappen onder ``root``."""
    label = os.path.basename(root.rstrip("\\/")) or root
    try:
        entries = listdir(root)
    except OSError as exc:
        yield ScannedFolder(root, label, "", error=_reason(exc), role=FolderRole.ERROR)
        return
    yield from _group_content(entries, "", 1, max_depth, cancel, listdir)


def _join(prefix: str, name: str) -> str:
    return f"{prefix}{os.sep}{name}" if prefix else name


def _group_content(entries, prefix, depth, max_depth, cancel, listdir) -> Iterator[ScannedFolder]:
    """Inhoud van het scanpad of van een groeperingsmap."""
    for entry in entries:
        if cancel is not None and cancel.cancelled:
            return
        relative = _join(prefix, entry.name)
        if not entry.is_dir:
            if is_video(entry.name):
                stem = os.path.splitext(entry.name)[0]
                yield ScannedFolder(entry.path, entry.name, relative, parse_folder_name(stem), role=FolderRole.FILE)
            continue
        yield from _folder(entry, relative, depth, max_depth, cancel, listdir)


def _folder(entry: Entry, relative, depth, max_depth, cancel, listdir) -> Iterator[ScannedFolder]:
    parsed = parse_folder_name(entry.name)
    try:
        children = listdir(entry.path)
    except OSError as exc:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, error=_reason(exc), role=FolderRole.ERROR)
        return
    videos = sum(1 for c in children if not c.is_dir and is_video(c.name))
    disc = any(c.is_dir and c.name.casefold() in DISC_FOLDERS for c in children)
    if (videos or disc) and parsed.year_range is None:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, role=FolderRole.MEDIA, videos=videos)
        return
    if not any(c.is_dir for c in children) and not videos:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, role=FolderRole.EMPTY)
        return
    if depth >= max_depth:
        yield ScannedFolder(entry.path, entry.name, relative, parsed, error=f"dieper dan {max_depth} niveaus, niet verder gezocht",
                            role=FolderRole.ERROR)
        return
    content = list(_group_content(children, relative, depth + 1, max_depth, cancel, listdir))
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
