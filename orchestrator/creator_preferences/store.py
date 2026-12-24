"""Recorded feedback: one JSON object per line, only ever added to. A change of mind is a new line; taking back is a line too.
Only `erase` removes anything, and only because the creator asked for it."""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Mapping

from .aspects import ASPECTS

FILE = "feedback.jsonl"
KINDS = ("remark", "instruction", "accepted", "rejected", "withdraw")
EVERYWHERE = "*"
PERSON = re.compile(r"human:\S.{0,79}")


class PreferenceError(ValueError):
    pass


def _validated(e: Mapping[str, Any]) -> dict:
    """remark: aspect, says (less | more | right | on | off), used. instruction: aspect, value. accepted / rejected: used per
    aspect. withdraw: entry. `project` is a slug; only an instruction may use "*" for every project."""
    if not isinstance(e, Mapping) or e.get("kind") not in KINDS:
        raise PreferenceError(f"kind must be one of {', '.join(KINDS)}")
    kind = e["kind"]
    fields = {"remark": ("aspect", "says", "used"), "instruction": ("aspect", "value"), "accepted": ("used",), "rejected": ("used",), "withdraw": ("entry",)}[kind]
    extra = set(e) - {"id", "at", "by", "kind", "project", "note", *fields}
    if extra:
        raise PreferenceError(f"unknown field(s): {', '.join(sorted(map(str, extra)))}")
    if not isinstance(e.get("by"), str) or not PERSON.fullmatch(e["by"]):
        raise PreferenceError("feedback needs the person who gave it: human:<name>")
    if not isinstance(e.get("note", ""), str) or len(e.get("note", "")) > 1000:
        raise PreferenceError("note must be text of at most 1000 characters")
    if kind == "withdraw":
        if not isinstance(e.get("entry"), str):
            raise PreferenceError("withdraw names the entry it takes back")
        return dict(e)
    project = e.get("project")
    if not isinstance(project, str) or not project.strip() or (project == EVERYWHERE and kind != "instruction"):
        raise PreferenceError("feedback belongs to one project; only an instruction can hold everywhere ('*')")
    try:
        if kind in ("accepted", "rejected"):
            return {**e, "used": {k: ASPECTS[k].clean(v) for k, v in e["used"].items()}}
        a = ASPECTS[e["aspect"]]
        if kind == "instruction":
            return {**e, "value": a.clean(e["value"])}
        words = ("on", "off") if a.switch else ("less", "more", "right")
        if e["says"] not in words:
            raise PreferenceError(f"{a.key}: a remark says {', '.join(words)}")
        return {**e, "used": a.clean(e["used"])}
    except KeyError as exc:
        raise PreferenceError(f"missing or unknown: {exc}") from exc
    except (AttributeError, TypeError, ValueError) as exc:
        raise PreferenceError(str(exc)) from exc


def _check_folder(folder: Path) -> None:
    """Feedback is personal. Inside a Git repository it may only lie where Git ignores it."""
    here = folder.resolve()
    root = next((p for p in (here, *here.parents) if (p / ".git").exists()), None)
    if root is None:
        return
    try:
        ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(here / FILE)], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ignored = False
    if not ignored:
        raise PreferenceError("this folder is part of a Git repository and not ignored; choose one outside it or under Projects/")


class Store:
    def __init__(self, folder: str | os.PathLike):
        self.path = Path(folder) / FILE

    def entries(self) -> list[dict]:
        """Every line, oldest first. A damaged line is an error that names it: nothing is skipped silently."""
        if not self.path.exists():
            return []
        out = []
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    out.append(_validated(json.loads(line)))
                    if not isinstance(out[-1].get("id"), str):
                        raise PreferenceError("no id")
                except ValueError as exc:
                    raise PreferenceError(f"line {n} of {FILE} is damaged ({exc}); correct or remove it by hand") from exc
        return out

    def add(self, **entry: Any) -> dict:
        e = _validated({**entry, "id": f"f-{uuid.uuid4().hex[:10]}", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
        known = {x["id"]: x for x in self.entries()}             # also refuses to add to a damaged file
        if e["kind"] == "withdraw" and known.get(e["entry"], {}).get("kind", "withdraw") == "withdraw":
            raise PreferenceError(f"there is no feedback {e['entry']!r} to take back")
        _check_folder(self.path.parent)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return e

    def valid(self) -> list[dict]:
        entries = self.entries()
        gone = {e["entry"] for e in entries if e["kind"] == "withdraw"}
        return [e for e in entries if e["kind"] != "withdraw" and e["id"] not in gone]

    def erase(self, *, person: str | None = None, project: str | None = None, everything: bool = False) -> int:
        """Remove the lines for good, with the lines that took them back. Returns how many went."""
        if sum((person is not None, project is not None, everything)) != 1:
            raise PreferenceError("say exactly one: a person, a project or everything")
        entries = self.entries()
        gone = {e["id"] for e in entries if everything or (person is not None and e["by"] == person) or (project is not None and e.get("project") == project)}
        keep = [e for e in entries if e["id"] not in gone and not (e["kind"] == "withdraw" and e["entry"] in gone)]
        if len(keep) < len(entries):
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in keep), encoding="utf-8", newline="\n")
            os.replace(tmp, self.path)
        return len(entries) - len(keep)
