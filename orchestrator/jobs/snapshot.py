"""All jobs in one JSON file, for the dashboard (`dashboard/desktop`, tab Productions)."""
from __future__ import annotations

import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from creator_state import util

from .files import Reader
from .job import STATUSES, read_job

SCHEMA_VERSION = 1
PRODUCT = "CreatorStudio jobs"
LIVE_AFTER_S, STALE_AFTER_S = 60, 900
_MARKS = ("project_state.json", "checkpoints", ".production.lock")


def project_folders(root: Path) -> tuple[list[Path], list[str]]:
    """Folders that hold a project, or what is left of one, and notes about the others."""
    base, notes, out = Path(root) / "Projects", [], []
    try:
        names = sorted(p for p in base.iterdir() if p.is_dir())
    except FileNotFoundError:
        return [], ["there is no folder Projects"]
    except OSError as exc:
        return [], [f"the folder Projects cannot be read ({type(exc).__name__})"]
    for p in names:
        if any((p / m).exists() for m in _MARKS):
            out.append(p)
        else:
            notes.append(f"Projects/{p.name} holds no project state and is not listed")
    return out, notes


def build_snapshot(root: Path, reader: Reader | None = None, now: datetime | None = None, prices=None, every: float | None = None) -> dict:
    now, reader = now or datetime.now(timezone.utc), reader or Reader()
    folders, notes = project_folders(root)
    jobs = [read_job(p, reader, now, prices) for p in folders]
    jobs.sort(key=lambda j: j["updated_at"] or "", reverse=True)
    jobs.sort(key=lambda j: STATUSES.index(j["status"]))
    counts = Counter(j["status"] for j in jobs)
    return {"schema_version": SCHEMA_VERSION, "product": PRODUCT, "read_only": True, "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "thresholds": {"live_after_seconds": max(LIVE_AFTER_S, 3 * (every or 0)), "stale_after_seconds": max(STALE_AFTER_S, 6 * (every or 0))},
            "written_every_seconds": every, "commands_run_in": "orchestrator", "counts": {s: counts[s] for s in STATUSES}, "jobs": jobs, "notes": notes}


def _ours(file: Path) -> bool:
    """Whether there is nothing to lose: no file, or a snapshot of this program. A file that cannot be read is an OSError and is not replaced."""
    for left in range(20, -1, -1):
        try:
            with open(file, "rb") as fh:
                return re.match(rb'\s*\{[^{}\[\]]*"product"\s*:\s*"' + PRODUCT.encode() + b'"', fh.read(400)) is not None
        except FileNotFoundError:
            return True
        except PermissionError:                 # a folder, or another program holds it for a moment
            if file.is_dir():
                return False
            if not left:
                raise
            time.sleep(0.05)


def write_snapshot(file: Path, snapshot: dict, root: Path) -> None:
    file = Path(file).resolve()
    if file.is_relative_to((Path(root) / "Projects").resolve()) or file.is_relative_to((Path(root) / "Incoming").resolve()):
        raise ValueError("the snapshot must not lie in Projects or Incoming")
    if not _ours(file):
        raise ValueError(f"{file.name} is there already and is not a snapshot of this program; it is not replaced")
    for left in range(20, -1, -1):
        try:
            return util.atomic_write_text(file, util.pretty_json(snapshot))
        except PermissionError:             # Windows: the dashboard is reading the old file
            if not left:
                raise
            time.sleep(0.05)


def watch(file: Path, root: Path, every: float, prices=None, rounds: int | None = None, say=print) -> None:
    """Writes again every `every` seconds until it is stopped. A round that cannot be written is reported; the file's age shows it too."""
    reader = Reader()
    while rounds is None or rounds > 0:
        try:
            write_snapshot(file, build_snapshot(root, reader, prices=prices, every=every), root)
        except OSError as exc:
            say(f"snapshot not written: {type(exc).__name__}: {os.strerror(exc.errno) if exc.errno else exc}")
        rounds = None if rounds is None else rounds - 1
        if rounds != 0:
            time.sleep(every)
