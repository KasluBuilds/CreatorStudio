"""What a check says about one file. `refused` means: do not use it like this; `look` means: usable, but a person should know."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

REFUSED, LOOK, UNKNOWN = "refused", "look", "unknown"
_ORDER = (REFUSED, UNKNOWN, LOOK)           # what could not be checked is worse than a remark, and never a pass


@dataclass(frozen=True)
class Problem:
    code: str
    level: str                  # refused | unknown | look
    message: str
    what_to_do: str = ""


@dataclass
class FileReport:
    name: str                   # place in the folder, never an absolute path
    kind: str | None = None     # video | audio | image | notes | subtitle
    facts: dict[str, Any] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        levels = {p.level for p in self.problems}
        return next((x for x in _ORDER if x in levels), "ok")

    def add(self, code: str, level: str, message: str, what_to_do: str = "") -> None:
        self.problems.append(Problem(code, level, message, what_to_do))

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "verdict": self.verdict, "facts": self.facts,
                "problems": [dict(vars(p)) for p in self.problems]}


@dataclass
class FolderReport:
    files: list[FileReport] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)       # of the folder as a whole
    left_out: list[dict] = field(default_factory=list)          # files that would not be catalogued, with the reason
    decoded: bool = True                                        # False: only the headers were read

    @property
    def verdict(self) -> str:
        levels = {p.level for p in self.problems} | {f.verdict for f in self.files}
        return next((x for x in _ORDER if x in levels), "ok")

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "decoded": self.decoded, "files": [f.to_dict() for f in self.files],
                "problems": [dict(vars(p)) for p in self.problems], "left_out": self.left_out}
