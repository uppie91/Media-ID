"""Generiek hernoemen: voorbeeld -> bevestiging -> hercontrole -> uitvoeren, met terugzetten en logboek.

Werkt met volledige paden en weet niets van films of series: de aanroeper maakt de lijst met
stappen (``RenameOp``). Daardoor werkt hetzelfde mechanisme straks ook voor series, seizoenen en
afleveringen.

Regels:

* nooit overschrijven: bestaat het doel al, dan gaat de hele actie niet door;
* vlak voor het uitvoeren wordt alles opnieuw gecontroleerd (bron nog aanwezig en ongewijzigd);
* stappen gaan in de opgegeven volgorde (eerst bestanden, dan de map waar ze in staan);
* mislukt een stap, dan worden de al gedane stappen in omgekeerde volgorde teruggezet;
* elke uitgevoerde actie komt in het logboek, zodat de laatste actie kan worden teruggedraaid.
"""

from __future__ import annotations

import ntpath
import posixpath
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from media_tools.application.ports.file_ops import RenameFileSystem, RenameLog
from media_tools.domain.target_names import WINDOWS_FORBIDDEN

MAX_NAME_LENGTH = 255
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _split(path: str) -> tuple[str, str]:
    """(map, naam) voor zowel Windows- als POSIX-paden."""
    module = ntpath if ("\\" in path or (len(path) > 1 and path[1] == ":")) else posixpath
    return module.split(path)


def name_of(path: str) -> str:
    return _split(path)[1]


def parent_of(path: str) -> str:
    return _split(path)[0]


def join(folder: str, name: str) -> str:
    module = ntpath if ("\\" in folder or (len(folder) > 1 and folder[1] == ":")) else posixpath
    return module.join(folder, name)


@dataclass(frozen=True)
class RenameOp:
    kind: str  # vrije omschrijving voor de gebruiker: 'map', 'bestand', 'ondertitel', 'seizoen', ...
    src: str   # volledig pad
    dst: str   # volledig pad (zelfde map, andere naam)
    selected: bool = True
    signature: tuple | None = None  # vastgelegd bij het voorbeeld; voor de hercontrole

    @property
    def changes(self) -> bool:
        return self.src != self.dst


def name_problems(name: str) -> list[str]:
    """Kan deze naam op Windows (en dus op de NAS via SMB)?"""
    problems = []
    if not name.strip():
        problems.append("lege naam")
    bad = sorted({ch for ch in name if ch in WINDOWS_FORBIDDEN or ch < " "})
    if bad:
        problems.append("verboden tekens: " + " ".join(repr(c) for c in bad))
    if name != name.rstrip(" ."):
        problems.append("eindigt op een punt of spatie")
    if len(name) > MAX_NAME_LENGTH:
        problems.append(f"langer dan {MAX_NAME_LENGTH} tekens")
    if name.split(".")[0].casefold() in RESERVED_NAMES:
        problems.append("gereserveerde naam")
    return problems


def _inside(path: str, folder: str) -> str | None:
    """Het deel van ``path`` na ``folder`` (met scheidingsteken), of ``None`` als het er niet in ligt."""
    for sep in ("\\", "/"):
        prefix = folder + sep
        if path.casefold().startswith(prefix.casefold()):
            return path[len(folder):]
    return None


def _current(path: str, earlier: list[RenameOp]) -> str:
    """Waar ``path`` nu (vóór het uitvoeren) staat, als eerdere stappen een bovenliggende map hernoemen."""
    for op in reversed(earlier):
        rest = _inside(path, op.dst)
        if rest is not None:
            path = op.src + rest
    return path


def _case_only(op: RenameOp) -> bool:
    return op.src != op.dst and op.src.casefold() == op.dst.casefold()


def check(ops: list[RenameOp], fs: RenameFileSystem, compare_signatures: bool = True) -> list[str]:
    """Alle bezwaren tegen het uitvoeren van de geselecteerde stappen. Leeg = veilig.

    De bron van een latere stap mag een pad zijn dat een eerdere stap pas oplevert (en omgekeerd)."""
    active = [op for op in ops if op.selected and op.changes]
    problems: list[str] = []
    created: set[str] = set()
    removed: set[str] = set()
    targets: set[str] = set()
    done: list[RenameOp] = []
    for op in active:
        label = f"{op.kind} '{name_of(op.src)}'"
        if parent_of(op.src) != parent_of(op.dst):
            problems.append(f"{label}: doel ligt in een andere map")
        for p in name_problems(name_of(op.dst)):
            problems.append(f"{label}: nieuwe naam {p}")
        src_now = _current(op.src, done)
        src_key = op.src.casefold()
        src_present = src_key in created or (src_key not in removed and fs.exists(src_now))
        if not src_present:
            problems.append(f"{label}: bestaat niet meer")
        elif compare_signatures and op.signature is not None and src_key not in created and fs.signature(src_now) != op.signature:
            problems.append(f"{label}: is gewijzigd sinds het voorbeeld")
        dst_key = op.dst.casefold()
        if dst_key in targets:
            problems.append(f"{label}: meerdere stappen krijgen dezelfde naam '{name_of(op.dst)}'")
        targets.add(dst_key)
        dst_now = _current(op.dst, done)
        if not _case_only(op) and (dst_key in created or (dst_key not in removed and fs.exists(dst_now))):
            problems.append(f"{label}: '{name_of(op.dst)}' bestaat al (wordt nooit overschreven)")
        removed.add(src_key)
        created.discard(src_key)
        created.add(dst_key)
        removed.discard(dst_key)
        done.append(op)
    return problems


def with_signatures(ops: list[RenameOp], fs: RenameFileSystem) -> list[RenameOp]:
    """Leg bij het voorbeeld vast hoe de bronnen er nu uitzien (voor de hercontrole)."""
    out: list[RenameOp] = []
    for op in ops:
        now = _current(op.src, [o for o in out if o.changes])
        sig = fs.signature(now) if op.changes and fs.exists(now) else None
        out.append(replace(op, signature=sig))
    return out


@dataclass
class RenameResult:
    ok: bool
    done: list[RenameOp] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # hercontrole of fout tijdens uitvoeren
    rolled_back: bool = False
    rollback_problems: list[str] = field(default_factory=list)
    batch_id: str | None = None

    def summary(self) -> str:
        if self.ok:
            return f"{len(self.done)} {'naam' if len(self.done) == 1 else 'namen'} gewijzigd"
        if not self.done and not self.rolled_back:
            return "Niets gewijzigd: " + "; ".join(self.problems)
        text = "Fout tijdens hernoemen: " + "; ".join(self.problems)
        if self.rolled_back and not self.rollback_problems:
            return text + ". Alle gedane stappen zijn teruggezet."
        return text + ". Terugzetten lukte niet volledig: " + "; ".join(self.rollback_problems)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _record(batch_id: str, action: str, ops: list[RenameOp], status: str, **extra) -> dict:
    return {
        "batch": batch_id,
        "time": _now(),
        "action": action,
        "status": status,
        "ops": [{"kind": op.kind, "src": op.src, "dst": op.dst} for op in ops],
        **extra,
    }


class RenameService:
    def __init__(self, fs: RenameFileSystem, log: RenameLog, new_id: Callable[[], str] | None = None) -> None:
        self.fs = fs
        self.log = log
        self._new_id = new_id or (lambda: uuid.uuid4().hex[:12])

    def prepare(self, ops: list[RenameOp]) -> tuple[list[RenameOp], list[str]]:
        """Voor het voorbeeld: stappen met vastgelegde toestand, plus bezwaren die er nu al zijn."""
        prepared = with_signatures(ops, self.fs)
        return prepared, check(prepared, self.fs, compare_signatures=False)

    def apply(self, ops: list[RenameOp], action: str = "hernoemen", extra: dict | None = None) -> RenameResult:
        """Hercontrole en uitvoeren. Bij een fout worden gedane stappen teruggezet."""
        active = [op for op in ops if op.selected and op.changes]
        if not active:
            return RenameResult(False, problems=["geen stappen geselecteerd"])
        problems = check(active, self.fs)
        if problems:
            return RenameResult(False, problems=problems)
        batch_id = self._new_id()
        done: list[RenameOp] = []
        for op in active:
            try:
                self.fs.rename(op.src, op.dst)
            except OSError as exc:
                reason = exc.strerror or str(exc)
                result = RenameResult(False, done=list(done), problems=[f"{op.kind} '{name_of(op.src)}': {reason}"], batch_id=batch_id)
                self._rollback(result)
                self.log.append(_record(batch_id, action, done, "teruggezet" if not result.rollback_problems else "half",
                                        error=result.problems[0], rollback_problems=result.rollback_problems, **(extra or {})))
                return result
            done.append(op)
        self.log.append(_record(batch_id, action, done, "ok", **(extra or {})))
        return RenameResult(True, done=done, batch_id=batch_id)

    def _rollback(self, result: RenameResult) -> None:
        result.rolled_back = True
        for op in reversed(result.done):
            try:
                self.fs.rename(op.dst, op.src)
            except OSError as exc:
                result.rollback_problems.append(f"'{name_of(op.dst)}' -> '{name_of(op.src)}': {exc.strerror or exc}")

    # --- terugdraaien ------------------------------------------------------------------

    def last_undoable(self) -> dict | None:
        """De laatste geslaagde actie die nog niet is teruggedraaid."""
        undone = set()
        for entry in reversed(self.log.entries()):
            if entry.get("status") != "ok":
                continue
            if entry.get("undo_of"):
                undone.add(entry["undo_of"])
                continue
            if entry.get("batch") not in undone:
                return entry
        return None

    def undo_ops(self, entry: dict) -> list[RenameOp]:
        ops = [RenameOp(o["kind"], o["dst"], o["src"]) for o in reversed(entry.get("ops", []))]
        return with_signatures(ops, self.fs)

    def undo(self, entry: dict) -> RenameResult:
        return self.apply(self.undo_ops(entry), "terugdraaien", {"undo_of": entry["batch"]})
