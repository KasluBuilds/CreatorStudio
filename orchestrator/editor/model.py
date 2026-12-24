"""Editor data model: configuration, decision/suggestion records, asset needs and the result."""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any

from edit_plan.issues import ValidationReport
from edit_plan.schema import EditPlan

TITLE_MAX_S = 5.0       # Resolve's Text+ route cannot hold a title longer than this (see edit_plan README)


@dataclass(frozen=True)
class EditorConfig:
    """Implementer's working defaults, NOT creator decisions or universal editing rules. Times are seconds."""
    coverage: str = "brief"                 # "brief": the arc's ranges; "full": everything the creator says, in order
    force_cold_open: bool = False           # place the brief's grounded hook first even if the chosen arc does not
    # pauses
    pause_threshold_s: float = 1.0          # longer silences may be tightened when transcript AND audio agree
    kept_pause_s: float = 0.5               # what remains of a tightened pause
    named_pause_kept_s: float = 0.8         # the same for a pause the brief wants kept "unless audio shows it is dead air"
    transcript_only_threshold_s: float | None = 2.5   # without audio data; None = never tighten on one source
    transcript_only_kept_s: float = 1.0
    word_handle_s: float = 0.15             # room left around words where a chosen range starts or ends
    protected_hold_s: float = 1.0           # room left where a joke, reveal or demonstration starts/ends a range
    # repeated takes
    cut_restarts: bool = True
    restart_min_words: int = 3              # unfinished start, then the full version
    exact_repeat_min_words: int = 6         # shorter exact repetition reads as emphasis and is only suggested
    repeat_max_gap_s: float = 2.0
    # pictures
    broll_min_s: float = 2.0
    broll_max_s: float = 6.0
    broll_spacing_s: float = 6.0
    visual_need_every_s: float = 30.0       # a longer stretch without any visual change asks for support
    max_visual_needs: int = 8
    titles: bool = True
    title_s: float = 3.0
    title_spacing_s: float = 30.0
    max_titles: int = 4
    # sound
    music: bool = True
    music_gain_db: int = -26
    # captions
    captions: bool = False
    caption_max_chars: int = 42
    caption_max_s: float = 4.0
    caption_min_s: float = 1.0                  # aimed at: a line spoken faster than that is shown as long as there is room

    def __post_init__(self) -> None:
        if self.coverage not in ("brief", "full"):
            raise ValueError("coverage must be 'brief' or 'full'")
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            if f.name == "coverage":
                continue
            if f.name.endswith("_s"):
                if v is None and f.name == "transcript_only_threshold_s":
                    continue
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    raise ValueError(f"{f.name} must be a finite number of seconds >= 0")
            elif isinstance(f.default, bool):
                if not isinstance(v, bool):
                    raise ValueError(f"{f.name} must be true or false")
            elif isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"{f.name} must be an integer")
        if max(self.kept_pause_s, self.named_pause_kept_s) >= self.pause_threshold_s or (
                self.transcript_only_threshold_s is not None
                and self.transcript_only_kept_s >= self.transcript_only_threshold_s):
            raise ValueError("the kept pause must be shorter than the threshold that triggers tightening")
        if min(self.restart_min_words, self.exact_repeat_min_words) < 2:
            raise ValueError("repeat rules need at least 2 words")
        if not 0 < self.broll_min_s <= self.broll_max_s:
            raise ValueError("0 < broll_min_s <= broll_max_s is required")
        if not 0 < self.title_s <= TITLE_MAX_S or not 0 < self.caption_max_s <= TITLE_MAX_S:
            raise ValueError(f"title_s and caption_max_s must be in (0, {TITLE_MAX_S:g}]")
        if self.caption_min_s > self.caption_max_s:
            raise ValueError("caption_min_s must not be longer than caption_max_s")
        if self.caption_max_chars < 10:
            raise ValueError("caption_max_chars must be at least 10")
        if not -60 <= self.music_gain_db <= -12:
            raise ValueError("music_gain_db must be in [-60, -12]: music stays clearly under speech")


@dataclass(frozen=True)
class Record:
    """One decision or suggestion. Source range: half-open source frames. Record range: timeline frames."""
    record_id: str
    kind: str                       # range | cold_open | pause | repeat | filler | asset | title | caption_timing | context
    action: str                     # kept | tightened | cut | placed | skipped | estimated | suggested
    reason: str
    evidence: tuple[str, ...]
    confidence: float               # rule of thumb in 0..1, not calibrated
    source_id: str | None = None
    source_in: int | None = None
    source_out: int | None = None
    record_in: int | None = None
    record_out: int | None = None
    brief_item_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = {f.name: getattr(self, f.name) for f in dataclasses.fields(self)}
        d["evidence"] = list(self.evidence)
        return d


class Log:
    """Collects records with ids in creation order, so equal input gives an equal log."""

    def __init__(self, prefix: str):
        self.prefix, self.items = prefix, []

    def add(self, kind: str, action: str, reason: str, evidence=(), confidence: float = 0.9, **where: Any) -> None:
        self.items.append(Record(f"{self.prefix}{len(self.items) + 1}", kind, action, reason, tuple(evidence),
                                 confidence, **where))


@dataclass(frozen=True)
class AssetNeed:
    """Visual support the edit would benefit from. `need_id` depends only on the footage position and kind, so an
    asset delivered with this `need_id` lands in the same place when the edit is built again."""
    need_id: str
    kind: str                       # b_roll | diagram (title_card, label, music, sfx are part of the shared contract)
    description: str
    keywords: tuple[str, ...]
    record_in: int
    duration_frames: int
    brief_item_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = {f.name: getattr(self, f.name) for f in dataclasses.fields(self)}
        d["keywords"] = list(self.keywords)
        return d


@dataclass(frozen=True)
class EditorResult:
    plan: EditPlan | None           # None = refused; `report` says why and what is needed
    report: ValidationReport        # edit_plan validation plus the editor's own EDITOR_* issues
    decisions: tuple[Record, ...] = ()
    suggestions: tuple[Record, ...] = ()
    asset_needs: tuple[AssetNeed, ...] = ()
    stats: dict[str, float] = field(default_factory=dict)      # seconds; see README

    def to_dict(self) -> dict[str, Any]:
        return {"plan": self.plan.to_dict() if self.plan is not None else None, "report": self.report.to_dict(),
                "decisions": [d.to_dict() for d in self.decisions],
                "suggestions": [s.to_dict() for s in self.suggestions],
                "asset_needs": [n.to_dict() for n in self.asset_needs], "stats": dict(self.stats)}
