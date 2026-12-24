"""The state directory of one assembly: which plan and project it belongs to, and the executor's journal.

Request keys carry only a short prefix of the plan hash and nothing about the project, so a journal is only meaningful
for the exact plan and project it was written for. `assembly_state.json` records both before the first change; any mismatch is refused.
"""
from __future__ import annotations

import json
import os
from typing import Any, Iterator, Optional, Sequence

from resolve_executor.executor import Executor
from resolve_executor.journal import JOURNAL_FILE, Journal
from resolve_executor.validation import Policy, inside

STATE_FILE = "assembly_state.json"
REPORT_FILE = "assembly_report.json"
SCHEMA = "timeline_assembly.state/1"

# What a person looks at when an operation may or may not have reached Resolve.
_INSPECT = {
    "create_project": "Is a project with this name in the project list, and is it open?",
    "create_timeline": "Does the timeline exist with this rate, size and start timecode? If it exists with other "
                       "settings, delete it and record applied=False.",
    "add_track": "Does the timeline have one more track of this kind than 'pre' says?",
    "import_media": "Is each of these files in the media pool exactly once? If only some are, remove those from the "
                    "pool (not from disk) and record applied=False.",
    "append_segment": "Is there an item at 'record' on every track in 'expect'? If only the picture or only the sound "
                      "is there, delete it from the timeline and record applied=False.",
    "set_transform": "Do Zoom, Position and the other values in the Inspector match the request? If not, record "
                     "applied=False; the values are then set again.",
    "place_title": "Is the title on its track at 'record'? If not, delete the nested timeline 'Title <op_id>' (with - "
                   "for :) from the media pool if it exists, and record applied=False.",
    "add_marker": "Is there a marker at this frame (counted from the timeline start)?",
    "save_project": "Save the project by hand (Ctrl+S), then record applied=True.",
    "render_timeline": "Look at the render queue and at the output file. Record applied=True only for a complete file; "
                       "otherwise stop the job, remove the partial file, and record applied=False.",
}


class StateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


class CachedJournal(Journal):
    """The executor's journal, read from disk once. The executor scans all records for every request, and every record
    holds the items of a track, so re-reading the file each time makes a long timeline take cubic time."""

    def __init__(self, directory: str) -> None:
        self._cache: Optional[list[dict[str, Any]]] = None
        super().__init__(directory)

    def records(self) -> Iterator[dict[str, Any]]:
        if self._cache is None:
            self._cache = self._load()
        return iter(self._cache)

    def _load(self) -> list[dict[str, Any]]:
        """Like the base class, but a line that is JSON and not a record (`null`) counts as damage too."""
        out: list[dict[str, Any]] = []
        if os.path.isfile(self.path):
            with open(self.path, "rb") as fh:
                for n, line in enumerate(fh, 1):
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line.decode("utf-8"))
                    except ValueError:
                        rec = None
                    out.append(rec if isinstance(rec, dict) else {"event": "corrupt", "line": n})
        return out

    def append(self, event: str, **fields: Any) -> dict[str, Any]:
        self.records()
        rec = super().append(event, **fields)
        self._cache.append(rec)
        return rec


def write_json(path: str, data: Any) -> None:
    """Replace the file in one step, so an interruption leaves the old file or the new one, never half of one."""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True, default=str)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def check_location(state_dir: str, media_roots: Sequence[str]) -> None:
    """Journal, report and checkpoints are never written beside the originals."""
    real = [os.path.realpath(r) for r in media_roots]
    if inside(state_dir, media_roots) or inside(os.path.realpath(state_dir), real):
        raise StateError("STATE_IN_MEDIA_ROOT", f"the state directory {state_dir} lies inside a media root; nothing is "
                                                f"written beside the originals. Choose another directory")


def read_binding(state_dir: str) -> Optional[dict[str, Any]]:
    path = os.path.join(state_dir, STATE_FILE)
    if not os.path.lexists(path):
        if os.path.lexists(os.path.join(state_dir, JOURNAL_FILE)):
            raise StateError("STATE_UNBOUND", f"{state_dir} holds an operation journal but no {STATE_FILE}; it is not "
                                              f"known which plan it belongs to. Use a new state directory")
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise StateError("STATE_UNREADABLE", f"{STATE_FILE} cannot be read ({type(exc).__name__})") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise StateError("STATE_UNREADABLE", f"{STATE_FILE} does not have schema {SCHEMA!r}")
    return data


def check_binding(state_dir: str, plan_hash: str, project_name: str) -> bool:
    """True when the directory already belongs to this plan and project, False when it is new; else StateError."""
    data = read_binding(state_dir)
    if data is None:
        return False
    if data.get("plan_hash") != plan_hash:
        raise StateError("STATE_PLAN_CHANGED", f"this state directory belongs to plan {data.get('plan_hash')}, not "
                                               f"{plan_hash}. A changed plan needs a new state directory and timeline")
    if data.get("project_name") != project_name:
        raise StateError("STATE_PROJECT_CHANGED", f"this state directory belongs to project "
                                                  f"{data.get('project_name')!r}, not {project_name!r}")
    return True


def bind(state_dir: str, plan_hash: str, project_name: str, timeline: str) -> None:
    write_json(os.path.join(state_dir, STATE_FILE), {"schema": SCHEMA, "plan_hash": plan_hash,
                                                     "project_name": project_name, "timeline": timeline})


def open_journal(state_dir: str) -> CachedJournal:
    """The journal, refused if its end is torn: the next record would be glued to the torn line and lost."""
    path = os.path.join(state_dir, JOURNAL_FILE)
    try:
        if os.path.isfile(path) and os.path.getsize(path):
            with open(path, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                torn = fh.read(1) != b"\n"
        else:
            torn = False
        journal = CachedJournal(state_dir)
        bad = journal.corrupt_lines()
    except (OSError, ValueError) as exc:
        raise StateError("STATE_UNREADABLE", f"the state directory cannot be used ({type(exc).__name__}: {exc})") from exc
    if torn or bad:
        raise StateError("JOURNAL_CORRUPT", f"{JOURNAL_FILE} is damaged (lines {bad or 'last'}). Keep a copy, remove the "
                                            f"damaged line, and run again: an operation without a result is then "
                                            f"reported for inspection")
    return journal


def describe_uncertain(journal: Journal, state_dir: str) -> list[dict[str, Any]]:
    """Every operation that started and has no recorded result, with what to look at and the call that records it."""
    out = []
    for key in journal.uncertain_keys():
        rec = journal.state_of(key)["record"] or {}
        out.append({"key": key, "op_id": rec.get("op_id"), "kind": rec.get("kind"), "started": rec.get("time"),
                    "request": rec.get("request"), "expect": rec.get("expect"),
                    "inspect": _INSPECT.get(rec.get("kind"), "Inspect Resolve for the effect of this request."),
                    "record_with": f"timeline_assembly.resolve_uncertain({state_dir!r}, {key!r}, "
                                   f"applied=<True|False>, note='<what you saw in Resolve>')"})
    return out


def resolve_uncertain(state_dir: str, key: str, *, applied: bool, note: str) -> dict[str, Any]:
    """Record what an inspection of Resolve found for an operation reported as uncertain. Contacts nothing.

    A wrong answer is caught by the next run: it compares the timeline with the journal before it sends anything."""
    if not isinstance(applied, bool):
        raise ValueError("applied must be True or False")      # bool("no") is True
    if read_binding(state_dir) is None:
        raise StateError("STATE_MISSING", f"{state_dir} is not an assembly state directory")
    return Executor(None, Policy(), open_journal(state_dir)).resolve_uncertain(key, applied, note)
