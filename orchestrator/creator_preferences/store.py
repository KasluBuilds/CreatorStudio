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
ERASED = "human:(erased)"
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
    if isinstance(project, str):
        e = {**e, "project": (project := project.strip().casefold())}          # "My-video " and "my-video" are one project
    if not isinstance(project, str) or not project or (project == EVERYWHERE and kind != "instruction"):
        raise PreferenceError("feedback belongs to one project; only an instruction can hold everywhere ('*')")
    try:
        if kind in ("accepted", "rejected"):
            return {**e, "used": {k: ASPECTS[k].seen(v) for k, v in e["used"].items()}}
        a = ASPECTS[e["aspect"]]
        if kind == "instruction":
            return {**e, "value": a.clean(e["value"])}
        words = ("on", "off") if a.switch else ("less", "more", "right")
        if e["says"] not in words:
            raise PreferenceError(f"{a.key}: a remark says {', '.join(words)}")
        return {**e, "used": a.seen(e["used"])}
    except KeyError as exc:
        raise PreferenceError(f"missing or unknown: {exc}") from exc
    except (AttributeError, TypeError, ValueError) as exc:
        raise PreferenceError(str(exc)) from exc


def check_place(file: str | os.PathLike) -> None:
    """Feedback is personal. Inside a Git repository it may only lie where Git ignores it."""
    file = Path(file).resolve()
    here = file.parent
    root = next((p for p in (here, *here.parents) if (p / ".git").exists()), None)
    if root is None:
        return
    try:
        ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(file)], capture_output=True, timeout=20).returncode == 0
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
        for n, line in enumerate(self.path.read_bytes().split(b"\n"), 1):      # only this byte ends a line, whatever a note holds
            if line.strip():
                try:
                    out.append(_validated(json.loads(line.decode("utf-8"))))
                    if not isinstance(out[-1].get("id"), str):
                        raise PreferenceError("no id")
                except (ValueError, RecursionError) as exc:
                    raise PreferenceError(f"line {n} of {FILE} is damaged ({exc}); correct or remove it by hand") from exc
        return out

    def add(self, **entry: Any) -> dict:
        e = _validated({**entry, "id": f"f-{uuid.uuid4().hex[:10]}", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
        known = {x["id"]: x for x in self.entries()}             # also refuses to add to a damaged file
        if e["kind"] == "withdraw" and known.get(e["entry"], {}).get("kind", "withdraw") == "withdraw":
            raise PreferenceError(f"there is no feedback {e['entry']!r} to take back")
        check_place(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+b") as f:
            end = f.seek(0, os.SEEK_END)
            if end:
                f.seek(end - 1)
            gap = "\n" if end and f.read(1) != b"\n" else ""         # the last line may have been typed by hand
            f.write((gap + json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        return e

    def valid(self) -> list[dict]:
        entries = self.entries()
        gone = {e["entry"] for e in entries if e["kind"] == "withdraw"}
        return [e for e in entries if e["kind"] != "withdraw" and e["id"] not in gone]

    def erase(self, *, person: str | None = None, project: str | None = None, everything: bool = False) -> int:
        """Remove the lines for good, with the lines that took them back. Returns how many went. What a person took back stays
        taken back: that line keeps neither the name nor the note."""
        if sum((person is not None, project is not None, everything)) != 1:
            raise PreferenceError("say exactly one: a person, a project or everything")
        project = project if project is None else project.strip().casefold()
        entries = self.entries()
        gone = {e["id"] for e in entries if everything or (person is not None and e["by"] == person) or (project is not None and e.get("project") == project)}
        stays = {e["id"] for e in entries if e["id"] not in gone}
        keep = []
        for e in entries:
            if e["kind"] == "withdraw" and e["entry"] in stays:
                keep.append({**{k: v for k, v in e.items() if k != "note"}, "by": ERASED} if e["id"] in gone else e)
            elif e["kind"] != "withdraw" and e["id"] in stays:
                keep.append(e)
        if keep != entries:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in keep), encoding="utf-8", newline="\n")
            os.replace(tmp, self.path)
        return len(entries) - len(keep)
