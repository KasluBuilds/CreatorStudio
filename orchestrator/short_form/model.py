"""Configuration and result types. Every result has a JSON-serialisable `to_dict()`."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

from edit_plan import EditPlan

from .platforms import DEFAULT_PLATFORMS, PlatformProfile


@dataclass(frozen=True)
class ShortsConfig:
    """Implementer defaults, not creator decisions. Limits of the platforms are in `platforms.py`, not here."""
    platforms: tuple[PlatformProfile, ...] = DEFAULT_PLATFORMS
    width: int = 1080
    height: int = 1920
    max_shorts: int = 5
    min_duration_s: float = 5.0
    max_duration_s: float = 90.0
    ideal_duration_s: tuple[float, float] = (12.0, 45.0)     # scores best; no effect on what is allowed
    max_promotional_share: float = 0.34     # upper limit for shorts that point to the long video; never a target
    require_hook: bool = True               # False: a short without its own hook is flagged instead of refused
    handle_before_s: float = 0.10           # extra picture and room tone, never reaching into neighbouring speech
    handle_after_s: float = 0.25
    captions: bool = True
    max_caption_chars: int = 15             # hard limit: one line clear of the right-hand controls of all three platforms
    min_caption_s: float = 0.6              # a wish: fast speech gives shorter captions, never longer lines
    max_pause_s: float = 0.7                # a longer pause in measured quiet is shortened (only with `quiet`)
    kept_pause_s: float = 0.35
    hook_title: bool = False                # show the concept's label as a title at the start
    hook_title_s: float = 2.5
    max_subject_travel: float = 0.10        # part of the source width the subject may move within one framing
    assumed_subject_width: float = 0.15     # used for a hint that gives no width
    min_pause_s: float = 0.30               # a framing change is allowed only in a pause at least this long
    min_framing_s: float = 1.5
    export_directory: str | None = None     # adds one export target per platform to each plan
    export_allowlist: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        lo, hi = self.ideal_duration_s
        ok = (0 < self.min_duration_s <= self.max_duration_s and 0 < lo <= hi and self.max_shorts >= 1
              and 0 <= self.max_promotional_share < 0.5 and self.handle_before_s >= 0 and self.handle_after_s >= 0
              and self.max_caption_chars >= 1 and self.min_caption_s > 0 and self.hook_title_s > 0
              and 0 < self.assumed_subject_width <= 1 and 0 <= self.max_subject_travel <= 1
              and 0 <= self.kept_pause_s < self.max_pause_s and self.min_pause_s > 0 and self.min_framing_s >= 0 and self.width >= 16 and self.height > self.width)
        if not ok:
            raise ValueError("ShortsConfig has a value outside its range (promotional share must stay below 0.5, "
                             "the frame must be vertical)")
        keys = [p.key for p in self.platforms]
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("ShortsConfig.platforms needs at least one profile, each with its own key")


@dataclass(frozen=True)
class Reason:
    """Why something was refused, or what a reviewer must look at."""
    code: str
    message: str


@dataclass(frozen=True)
class Rejected:
    concept_id: str
    reasons: tuple[Reason, ...]

    def codes(self) -> list[str]:
        return [r.code for r in self.reasons]


@dataclass(frozen=True)
class PlatformVariant:
    """One export of a short. All variants of a short show the same picture; they differ in name and in the checks."""
    platform: str
    file_name: str                          # without extension
    width: int
    height: int
    duration_s: float
    safe_area_ok: bool                      # False: text may sit under the platform's controls, see checks
    cautions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Short:
    concept_id: str
    plan: EditPlan
    platforms: tuple[PlatformVariant, ...]
    checks: dict[str, Any]

    def flags(self) -> list[str]:
        return [f["code"] for f in self.checks["flags"]]


@dataclass(frozen=True)
class ShortsResult:
    shorts: tuple[Short, ...]
    rejected: tuple[Rejected, ...]
    problems: tuple[Reason, ...] = ()       # input that could not be used
    profiles: tuple[PlatformProfile, ...] = field(default=())
    notice: str = "Candidates for human review. Nothing here was watched or listened to."

    def to_dict(self) -> dict[str, Any]:
        return _plain(self)


def _plain(obj: Any) -> Any:
    if isinstance(obj, EditPlan):
        return obj.to_dict()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _plain(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj
