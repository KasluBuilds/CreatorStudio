"""Result types, output profiles and the one internal exception of the renderer."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

SAMPLE_RATE = 48000
PEAK_CEILING_DB = -1.0                       # the limiter only touches samples above this level


@dataclass(frozen=True)
class Problem:
    """`error` means there is no output file; `warning` means the file exists but a reviewer should know this."""
    code: str
    severity: str
    message: str
    detail: str = ""                         # end of ffmpeg's own error text, without user paths


@dataclass(frozen=True)
class LoudnessTarget:
    """Integrated loudness to aim for. -14 LUFS is an IMPLEMENTER DEFAULT, not a decision: loudness targets are
    OPEN in EDITING_ENGINE.md section 7."""
    integrated_lufs: float = -14.0


@dataclass(frozen=True)
class Profile:
    max_side: int | None                     # longest output side; None = the timeline size
    preset: str
    crf: int
    audio_bitrate: str


PROFILES = {"review": Profile(960, "veryfast", 26, "128k"), "final": Profile(None, "medium", 18, "192k")}


@dataclass(frozen=True)
class RenderResult:
    ok: bool
    path: str | None = None
    frames: int = 0
    width: int = 0
    height: int = 0
    duration_s: float = 0.0
    sha256: str | None = None
    problems: tuple[Problem, ...] = ()
    command_count: int = 0                   # external processes started, ffprobe included
    profile: str = ""
    plan_hash: str | None = None
    sources_checked: bool = False            # content hashes of all used sources matched the plan
    loudness: dict[str, float] | None = None  # None = loudness was not normalised

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["problems"] = [asdict(p) for p in self.problems]
        return d


class RenderError(Exception):
    """Stops a render with a coded problem. Only render_plan catches it."""

    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(f"{code}: {message}")
        self.problem = Problem(code, "error", message, detail)


def output_size(width: int, height: int, profile: Profile) -> tuple[int, int]:
    """Even output dimensions with the timeline's aspect; never larger than the timeline."""
    longest = max(width, height)
    if profile.max_side is None or longest <= profile.max_side:
        return width, height
    return tuple(max(2, 2 * round(v * profile.max_side / longest / 2)) for v in (width, height))
