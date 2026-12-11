"""Mappen onder een mediapad opsommen. Alleen-lezen: er wordt niets hernoemd, aangemaakt of geschreven.

Alleen mapnamen worden gelezen (``os.scandir``), geen bestanden en geen bestandsinhoud. Werkt ook
met UNC-paden zoals ``\\\\RASNAS\\Films-on-RasNas12`` op Windows.

Indeling die wordt herkend::

    \\\\RASNAS\\Films-on-RasNas12\\The Matrix (1999)            -> filmmap
    \\\\RASNAS\\Films-on-RasNas12\\A-D\\Avatar (2009)           -> 'A-D' is een groeperingsmap, Avatar de filmmap

Een map zonder jaartal waarvan minstens één submap wél een jaartal heeft, geldt als
groeperingsmap en wordt doorzocht (tot ``max_depth``). Elke andere map is een filmmap; wat
daaronder zit (Subs, Extras, ...) wordt niet bekeken.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator

from media_tools.domain.folder_names import ScannedFolder, parse_folder_name
from media_tools.domain.models import CancelToken

SKIP_PREFIXES = (".", "@", "#", "$", "~")
SKIP_NAMES = {"system volume information", "recycle.bin", "lost+found"}


def _skip(name: str) -> bool:
    return name.startswith(SKIP_PREFIXES) or name.lower() in SKIP_NAMES


def _subdirs(path: str) -> list[tuple[str, str]]:
    """(naam, pad) van de submappen, gesorteerd zonder hoofdlettergevoeligheid. Kan OSError geven."""
    with os.scandir(path) as entries:
        found = [(e.name, e.path) for e in entries if not _skip(e.name) and e.is_dir(follow_symlinks=False)]
    return sorted(found, key=lambda item: item[0].casefold())


def scan_folders(
    root: str,
    max_depth: int = 2,
    cancel: CancelToken | None = None,
    listdir: Callable[[str], list[tuple[str, str]]] = _subdirs,
) -> Iterator[ScannedFolder]:
    """Geef elke filmmap onder ``root`` (en mappen die niet gelezen konden worden)."""
    try:
        top = listdir(root)
    except OSError as exc:
        yield ScannedFolder(root, os.path.basename(root.rstrip("\\/")) or root, "", error=_reason(exc))
        return
    yield from _walk(top, "", 1, max_depth, cancel, listdir)


def _walk(entries, prefix, depth, max_depth, cancel, listdir) -> Iterator[ScannedFolder]:
    for name, path in entries:
        if cancel is not None and cancel.cancelled:
            return
        relative = f"{prefix}{os.sep}{name}" if prefix else name
        parsed = parse_folder_name(name)
        if parsed.year is None and depth < max_depth:
            try:
                children = listdir(path)
            except OSError as exc:
                yield ScannedFolder(path, name, relative, parsed, error=_reason(exc))
                continue
            if any(parse_folder_name(child).year is not None for child, _ in children):
                yield from _walk(children, relative, depth + 1, max_depth, cancel, listdir)
                continue
        yield ScannedFolder(path, name, relative, parsed)


def _reason(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "geen toegang"
    if isinstance(exc, FileNotFoundError):
        return "pad bestaat niet of is niet bereikbaar"
    return exc.strerror or exc.__class__.__name__
