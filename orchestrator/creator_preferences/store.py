"""Recorded feedback: one JSON object per line, only ever added to. A change of mind is a new line; taking back is a line too.
Only `erase` removes anything, and only because the creator asked for it."""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .aspects import ASPECTS

FILE = "feedback.jsonl"
KINDS = ("remark", "instruction", "accepted", "rejected", "withdraw", "confirm", "reject", "limit")
EVERYWHERE = "*"
ERASED = "human:(erased)"
PERSON = re.compile(r"human:\S.{0,79}")


class PreferenceError(ValueError):
    pass


# What a note may not hold: beginnings of words, Croatian and English, without diacritics. A heuristic: it misses much and is sometimes wrong.
_PERSONAL = {
    "health": r"dijagnoz|diagnos|depresi|depress|anksio|anxiety|tumor|cancer|dijabet|diabet|epileps|adhd|autis|hiv\b|bolest|bolesn|illness|disease|disabilit|invalidit|trudn|pregnan|terapij|therap|lijekov|medicat|migren|migraine|psihijat|psychiat",
    "religion": r"katoli|catholic|musliman|muslim|islam|pravoslav|zidov|jewish|judais|hindu|budis|buddhis|krscan|christian|ateis|atheis|religij|religio|vjernik|crkv|church",
    "politics": r"politi[ck]|glasao za|glasala za|glasac|voted for|voter|ljevicar|desnicar|left-wing|right-wing|republican|komunis|communis|socijalis|socialis|fasis|fascis|nacionalis|nationalis|sindikat|trade union",
    "sexuality": r"gay\b|lezb|lesbi|homoseks|homosex|biseks|bisex|transrod|transgender|seksualn|sexual",
    "origin": r"etnic|ethnic|nacionalnost|nationality|rasn[aeio]\b|racial",
    "criminal record": r"osudivan|kaznjavan|criminal record|convicted"}


# No person: placeholders of the help text, the mark of an erased person, names of models. Only when the whole name is made of such words: "Claude Monet" is a person.
_NOBODY = re.compile(r"(?:name|ime|your|erased|user|human|person|model|ai|bot|assistant|agent|claude|anthropic|opus|sonnet|haiku|fable|code|codex|(?:chat)?gpt\w*|openai|"
                     r"gemini|gemma|google|pro|flash|mini|turbo|llama|mistral|copilot|deepseek|qwen|grok)\d*|\d+o?")


def nobody(by: str) -> bool:
    name = by.removeprefix("human:").casefold()
    return "<" in name or ">" in name or all(_NOBODY.fullmatch(w) for w in re.findall(r"[^\W_]+", name))


def personal(text: str) -> str | None:
    """The kind of sensitive personal information the text seems to hold, or None when no listed word is in it."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text.casefold().replace("\u0111", "d")) if not unicodedata.combining(c))
    return next((what for what, words in _PERSONAL.items() if re.search(rf"\b(?:{words})", plain)), None)


def _validated(e: Mapping[str, Any]) -> dict:
    """remark: aspect, says (less | more | right | on | off), used. instruction: aspect, value. accepted / rejected: used per
    aspect. withdraw: entry. confirm, reject, limit: aspect, value, seen (ids of the feedback the answer is about). `project` is a slug; only an instruction may use "*" for every project;
    confirm and reject always do."""
    if not isinstance(e, Mapping) or e.get("kind") not in KINDS:
        raise PreferenceError(f"kind must be one of {', '.join(KINDS)}")
    kind = e["kind"]
    fields = {"remark": ("aspect", "says", "used"), "instruction": ("aspect", "value"), "accepted": ("used",), "rejected": ("used",), "withdraw": ("entry",)}.get(kind, ("aspect", "value", "seen"))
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
    if not isinstance(project, str) or not project or (project == EVERYWHERE and kind not in ("instruction", "confirm", "reject")):
        raise PreferenceError("feedback belongs to one project; only an instruction can hold everywhere ('*')")
    if kind in ("confirm", "reject") and project != EVERYWHERE:
        raise PreferenceError(f"{kind} is about a general rule: project is '*'")
    if kind in ("confirm", "reject", "limit") and not (isinstance(e.get("seen"), list) and e["seen"] and all(isinstance(x, str) for x in e["seen"])):
        raise PreferenceError(f"{kind} names the feedback it is about")
    try:
        if kind in ("accepted", "rejected"):
            return {**e, "used": {k: ASPECTS[k].seen(v) for k, v in e["used"].items()}}
        a = ASPECTS[e["aspect"]]
        if kind in ("instruction", "confirm", "reject", "limit"):
            return {**e, "value": a.clean(e["value"])}
        words = ("on", "off") if a.switch else ("less", "more", "right")
        if e["says"] not in words:
            raise PreferenceError(f"{a.key}: a remark says {', '.join(words)}")
        return {**e, "used": a.seen(e["used"])}
    except KeyError as exc:
        raise PreferenceError(f"missing or unknown: {exc}") from exc
    except (AttributeError, TypeError, ValueError) as exc:
        raise PreferenceError(str(exc)) from exc


def alive(entries: Sequence[Mapping[str, Any]]) -> list[dict]:
    """The entries that hold: without those taken back, and without the lines that did so."""
    gone = {e["entry"] for e in entries if e["kind"] == "withdraw"}
    return [e for e in entries if e["kind"] != "withdraw" and e["id"] not in gone]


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
    def __init__(self, folder: str | os.PathLike, clock: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.timezone.utc)):
        self.path = Path(folder) / FILE
        self.clock = clock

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
        e = _validated({**entry, "id": f"f-{uuid.uuid4().hex[:10]}", "at": self.clock().isoformat(timespec="seconds")})
        if nobody(e["by"]):                                # only new entries, too
            raise PreferenceError(f"{e['by']!r} is not the name of a person; if it is yours, write it in full")
        if what := personal(e.get("note", "")):            # only new notes: an old file stays readable
            raise PreferenceError(f"the note seems to say something personal ({what}), which does not belong here; write only what it says about the video")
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
        return alive(self.entries())

    def erase(self, *, person: str | None = None, project: str | None = None, everything: bool = False) -> int:
        """Remove the lines for good, with the lines that took them back. Returns how many went. What a person took back stays
        taken back, and a rule they turned down stays down: those lines keep neither the name nor the note."""
        if sum((person is not None, project is not None, everything)) != 1:
            raise PreferenceError("say exactly one: a person, a project or everything")
        project = project if project is None else project.strip().casefold()
        entries = self.entries()
        gone = {e["id"] for e in entries if everything or (person is not None and e["by"] == person) or (project is not None and e.get("project") == project)}
        stays = {e["id"] for e in entries if e["id"] not in gone}
        holds = {e["id"] for e in alive(entries)}
        keep = []
        for e in entries:
            about = [x for x in e.get("seen", ()) if x in stays]
            if e["by"] == ERASED and "seen" in e and not about:         # nobody's answer about feedback that is gone
                continue
            if e["id"] in gone and e["id"] in holds and e["kind"] in ("reject", "limit") and about:     # of a limit only "not in general" is left
                keep.append({**{k: v for k, v in e.items() if k != "note"}, "kind": "reject", "project": EVERYWHERE, "seen": about, "by": ERASED})
            elif e["kind"] == "withdraw" and e["entry"] in stays:
                keep.append({**{k: v for k, v in e.items() if k != "note"}, "by": ERASED} if e["id"] in gone else e)
            elif e["kind"] != "withdraw" and e["id"] in stays:
                keep.append(e)
        if keep != entries:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in keep), encoding="utf-8", newline="\n")
            os.replace(tmp, self.path)
        return len(entries) - len(keep)
