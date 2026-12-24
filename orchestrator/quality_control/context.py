"""What the checks share: the plan, the measured render, and cached measurements of the originals.

A check returns `Outcome(issues, measured)` or raises `NotRun` / `NotApplicable`. Anything a check needs and cannot get
raises `NotRun` with the reason, so a missing tool or an unusable plan can never look like a passed check.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from edit_plan import EditPlan, ValidationReport, validate_plan

from . import media
from .plan_map import PlanMap, Span
from .report import Issue, make_issue
from .thresholds import QCThresholds


class NotRun(Exception):
    """The check could not be carried out; the message says why. `code` is the ToolError code, if a tool was the cause."""

    def __init__(self, reason: str, code: str = "") -> None:
        super().__init__(reason)
        self.code = code


class NotApplicable(Exception):
    """The plan has nothing this check is about."""


@dataclass
class Outcome:
    issues: list[Issue] = field(default_factory=list)
    measured: dict[str, Any] = field(default_factory=dict)
    for_person: list[str] = field(default_factory=list)      # named parts this check could not decide


def usable_transcript(transcript: Any) -> tuple[dict[str, list[dict]] | None, str]:
    """The transcript if every entry has the agreed shape, else None and the reason."""
    if transcript is None:
        return None, "no transcript was given"
    if not isinstance(transcript, Mapping):
        return None, "the transcript is not a mapping of source ids"
    out: dict[str, list[dict]] = {}
    for sid, entries in transcript.items():
        if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
            return None, f"the transcript of source {sid!r} is not a list"
        for n, e in enumerate(entries):
            ok = (isinstance(e, Mapping) and isinstance(e.get("text"), str)
                  and all(type(e.get(k)) is int for k in ("start_frame", "end_frame"))
                  and 0 <= e["start_frame"] < e["end_frame"])
            if not ok:
                return None, f"entry {n} of the transcript of source {sid!r} is malformed"
        out[sid] = [dict(e) for e in entries]
    return out, ""


class Context:
    def __init__(self, plan: EditPlan, path: str | None, *, profile: str, transcript: Any, limits: QCThresholds,
                 verify_sources: bool, backend: str, runner: media.Runner | None, timeout_s: float) -> None:
        self.plan, self.path, self.profile, self.limits = plan, path, profile, limits
        self.verify_sources, self.backend, self.runner, self.timeout_s = verify_sources, backend, runner, timeout_s
        self.transcript, self.transcript_problem = usable_transcript(transcript)
        self.validation: ValidationReport = validate_plan(plan, transcript=self.transcript, backend=backend)
        self.file_ok = bool(path) and os.path.isfile(path) and os.path.getsize(path) > 0
        self._cache: dict[Any, Any] = {}

    def _once(self, key: Any, make) -> Any:
        """Compute once; a failure is remembered and raised again for every check that needs the value."""
        if key not in self._cache:
            try:
                self._cache[key] = make()
            except (media.ToolError, NotRun) as exc:
                self._cache[key] = NotRun(str(exc), exc.code)
        value = self._cache[key]
        if isinstance(value, NotRun):
            raise NotRun(str(value), value.code)
        return value

    @property
    def map(self) -> PlanMap:
        def make() -> PlanMap:
            try:
                return PlanMap(self.plan, self.validation.total_duration_frames)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise NotRun(f"the plan is not usable ({type(exc).__name__}: {exc})") from None
        return self._once("map", make)

    @property
    def facts(self) -> media.MediaFacts:
        def make() -> media.MediaFacts:
            if not self.file_ok:
                raise NotRun("there is no rendered file")
            return media.probe(self.path, runner=self.runner)
        return self._once("facts", make)

    @property
    def signal(self) -> media.Signal:
        def make() -> media.Signal:
            f = self.facts
            if f.video is None and f.audio is None:
                raise NotRun("the file has no picture and no sound")
            return media.measure(self.path, self.limits, video=f.video is not None, audio=f.audio is not None,
                                 frame_s=float(1 / self.map.rate), runner=self.runner, timeout=self.timeout_s)
        return self._once("signal", make)

    # -------------------------------------------------------------- originals
    def raw(self, path: str, graph: str, kind: str, **window: Any) -> bytes:
        """Decoded pictures or samples of a file; NotRun when there are none."""
        if not path or not os.path.isfile(path):
            raise NotRun("the file is not available")
        try:
            return media.decode_raw(path, graph, kind, runner=self.runner, timeout=self.timeout_s, **window)
        except media.ToolError as exc:
            raise NotRun(str(exc), exc.code) from None

    def source_signal(self, span: Span, start: int, end: int, kind: str, **settings: Any) -> media.Signal | None:
        """Measure what the original holds where the timeline frames [start, end) come from. None = not possible."""
        pad = 1.0 / float(self.map.rate) if kind == "video" else 0.0     # seeking may land one frame later
        t0 = float(span.source_time(start, self.map.rate)) - pad
        length = float((end - start) / self.map.rate) + 2 * pad
        return self.file_signal(span.source, t0, length, kind, **settings)

    def file_signal(self, source, start_s: float, length_s: float, kind: str, **settings: Any) -> media.Signal | None:
        def make() -> media.Signal:
            if not os.path.isfile(source.path):
                raise NotRun("the original is not available")
            still = source.is_still
            sig = media.measure(source.path, self.limits, video=kind == "video", audio=kind == "audio",
                                frame_s=float(1 / self.map.rate), start_s=None if still else start_s,
                                length_s=None if still else length_s, runner=self.runner, timeout=self.timeout_s,
                                **settings)
            if sig.errors or not (sig.frames or sig.windows):
                raise NotRun("the original could not be measured")
            return sig
        key = (source.source_id, round(start_s, 4), round(length_s, 4), kind, tuple(sorted(settings.items())))
        try:
            return self._once(key, make)
        except NotRun:
            return None

    # ----------------------------------------------------------------- issues
    def issue(self, code: str, check_id: str, evidence: str, *, frames: tuple[int, int] | None = None,
              **kw: Any) -> Issue:
        timecode = None
        if frames is not None:
            try:
                timecode = self.map.timecode(frames[0])
            except NotRun:
                pass                                       # an unusable plan has no positions; plan_valid reports it
        return make_issue(code, check_id, evidence, frames=frames, timecode=timecode, **kw)
