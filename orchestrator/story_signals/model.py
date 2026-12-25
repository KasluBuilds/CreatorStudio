"""What the analysis returns. Everything carries the words it rests on, their time and the rule that found them."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VERSION = "0.1"
SIGNALS = ("importance", "hook", "payoff", "emotion", "needs_context")
CAP = 0.5                        # word rules never claim more; the Creative Director holds its own word rules to the same limit
DECIDE = 0.22                    # one strong rule reaches it, a weak one does not. Below it no kind is suggested; the alternatives are given instead,
ASK = 0.1                        # and from here on with a question for a person


class SignalsError(ValueError):
    """The input cannot be read; the message names the row."""


@dataclass(frozen=True)
class Evidence:
    rule: str
    words: tuple[str, ...]       # exactly as they stand in the line at this time
    source_id: str
    start_s: float               # of the line the words are in
    end_s: float
    adds: dict[str, float]       # signal -> weight; a signal is 1 - product of (1 - weight)
    note: str = ""


@dataclass
class SegmentSignals:
    index: int                   # position in the input
    source_id: str
    start_s: float
    end_s: float
    text: str
    speaker: str | None
    verification: str
    state: str                   # ranked | not_ranked
    reason: str
    rank: int | None = None
    score: float = 0.0
    scores: dict[str, float] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    kind: str | None = None      # suggested MomentKind value, only at DECIDE or more
    confidence: float = 0.0      # in the kind, not in the rank
    alternatives: list[dict] = field(default_factory=list)       # [{kind, confidence}]
    question: str | None = None


@dataclass
class StorySignals:
    """Lines are named by `index` everywhere. Lists are in recording order unless a rank is given."""
    segments: list[SegmentSignals] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    promises: list[dict] = field(default_factory=list)
    callbacks: list[dict] = field(default_factory=list)
    repeats: list[dict] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)
    transitions: list[dict] = field(default_factory=list)
    pacing: dict[str, Any] = field(default_factory=dict)
    pictures: list[dict] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)                 # what only a person can settle
    notes: list[str] = field(default_factory=list)               # what weakens this result
    version: str = VERSION

    def ranked(self) -> list[SegmentSignals]:
        return sorted((s for s in self.segments if s.state == "ranked"), key=lambda s: s.rank)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
