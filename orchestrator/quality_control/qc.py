"""run_qc: every check, one record each, one verdict."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace
from typing import Any, Callable

from edit_plan import EditPlan

from . import content_checks as c
from . import plan_checks as p
from . import render_checks as r
from .context import Context, NotApplicable, NotRun, Outcome
from .correctors import propose
from .report import CheckRecord, Issue, QCReport, verdict_of
from .rules import HUMAN_REVIEW
from .thresholds import QCThresholds

PROFILES = ("review", "final")


@dataclass(frozen=True)
class Check:
    check_id: str
    description: str
    run: Callable[[Context], Outcome]
    required: bool = True          # a required check that did not run makes the verdict "incomplete"


CHECKS: tuple[Check, ...] = (
    Check("file_present", "The rendered file exists and is not empty", r.file_present),
    Check("container_codec", "Container, codecs and pixel format", r.container_codec),
    Check("streams_present", "Picture and sound streams as planned", r.streams_present),
    Check("frame_size", "Frame size and aspect ratio", r.frame_size),
    Check("frame_rate", "Exact, constant frame rate", r.frame_rate),
    Check("frame_count", "Decoded frame count equals the plan", r.frame_count),
    Check("full_decode", "The whole file decodes without errors", r.full_decode),
    Check("av_length", "Picture and sound start together and have the planned length", r.av_length),
    Check("picture_content", "The planned pictures and texts are shown (samples)", c.picture_content),
    Check("sound_content", "The planned sound is heard (level over time)", c.sound_content),
    Check("black_frames", "No unplanned black frames", r.black_frames),
    Check("frozen_picture", "No unplanned frozen picture", r.frozen_picture),
    Check("silence", "No unplanned silence", r.silence),
    Check("audio_clipping", "Sample and true peak", r.audio_clipping),
    Check("channel_balance", "Every audio channel carries sound", r.channel_balance),
    Check("loudness", "Integrated loudness and loudness range", r.loudness),
    Check("plan_valid", "The edit plan validates", p.plan_valid),
    Check("base_track_gaps", "No accidental gaps in the base tracks", p.base_track_gaps),
    Check("short_shots", "No very short shots", p.short_shots),
    Check("dialogue_sentences", "No sentence cut off", p.dialogue_sentences, required=False),
    Check("music_against_speech", "Music below speech (average level)", p.music_against_speech, required=False),
    Check("caption_timing", "Caption time on screen and reading speed", p.caption_timing),
    Check("caption_lines", "Caption line length and number of lines", p.caption_lines),
    Check("caption_overlap", "One caption at a time", p.caption_overlap),
    Check("caption_sync", "Captions shown while their words are heard", p.caption_sync),
    Check("safe_area", "Text inside the frame and its safe area (estimated)", p.safe_area),
    Check("captions_quote_transcript", "Captions quote the transcript", p.captions_quote_transcript),
    Check("rights_cleared", "Rights stated for every source that is not the creator's", p.rights_cleared),
    Check("originals_unchanged", "Originals present and unchanged (sha256)", p.originals_unchanged),
)


def _required(check: Check, ctx: Context) -> bool:
    if check.check_id == "originals_unchanged":       # a review copy may skip re-hashing; a delivery may not
        return ctx.verify_sources or ctx.profile == "final"
    return check.required


def run_qc(plan: EditPlan, render_path: str | os.PathLike | None, *, profile: str = "review", transcript: Any = None,
           thresholds: QCThresholds | None = None, verify_sources: bool = True, runner: Any = None,
           backend: str = "local", timeout_s: float = 1800) -> QCReport:
    """Check a rendered file against the plan it was made from. Files are only read.

    `render_path` may be None (the render failed): the plan is still checked. `backend` is the one the plan was made
    for: "local" (ffmpeg renderer) or "resolve". `runner` replaces `subprocess.run`. `timeout_s` limits each decode.
    """
    if not isinstance(plan, EditPlan):
        raise TypeError("plan must be an EditPlan (use EditPlan.from_dict for untrusted data)")
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {PROFILES}")
    limits = thresholds or QCThresholds()
    path = None if render_path is None else os.path.abspath(render_path)
    ctx = Context(plan, path, profile=profile, transcript=transcript, limits=limits, verify_sources=verify_sources,
                  backend=backend, runner=runner, timeout_s=timeout_s)
    issues: list[Issue] = []
    records: list[CheckRecord] = []
    for_person: list[str] = []
    for check in CHECKS:
        required, outcome, status, reason = _required(check, ctx), Outcome(), "passed", None
        try:
            outcome = check.run(ctx)
            status = "failed" if outcome.issues else "passed"
        except NotApplicable as exc:
            status, reason = "not_applicable", str(exc)
        except NotRun as exc:
            status, reason = "not_run", str(exc)
        except Exception as exc:  # noqa: BLE001 - bad plan data must become a visible "not run", never a traceback
            status, reason = "not_run", f"internal error: {type(exc).__name__}: {exc}"
        found = [replace(i, auto_correction_safe=_correctable(plan, i, backend)) for i in outcome.issues]
        issues += found
        for_person += outcome.for_person
        records.append(CheckRecord(check.check_id, check.description, status, required, reason, outcome.measured,
                                   tuple(i.issue_id for i in found)))
    return QCReport(verdict_of(tuple(issues), tuple(records)), tuple(issues), tuple(records), profile, path,
                    file_sha256(path) if ctx.file_ok else None, ctx.validation.plan_hash,
                    (*for_person, *HUMAN_REVIEW),
                    _expectations(ctx, records), limits.describe())


# Which check decides each kind of expectation the plan states. A kind that is not listed needs a person.
_DECIDED_BY = {"total_duration_frames": "frame_count", "frame_rate": "frame_rate", "resolution": "frame_size",
               "no_gaps_on_base_tracks": "base_track_gaps", "sources_unmodified": "originals_unchanged",
               "captions_match_transcript": "captions_quote_transcript"}


def _expectations(ctx: Context, records: list[CheckRecord]) -> tuple[dict[str, Any], ...]:
    """The plan's own QC expectations with the result of the check that decides each. "needs_person" is not a pass."""
    status = {c.check_id: c.status for c in records}
    unmet = {e.path for e in ctx.validation.errors if e.code.startswith("QC_EXPECTATION_")}
    out = []
    for n, q in enumerate(ctx.plan.qc_expectations):
        by = _DECIDED_BY.get(q.kind)
        result = ("failed" if f"/qc_expectations/{n}" in unmet else status[by] if by else "needs_person")
        out.append({"qc_id": q.qc_id, "kind": q.kind, "description": q.description, "status": result,
                    "decided_by": by})
    return tuple(out)


def _correctable(plan: EditPlan, issue: Issue, backend: str) -> bool:
    try:
        return propose(plan, issue, backend) is not None
    except (KeyError, StopIteration, TypeError, ValueError, AttributeError):
        return False                                       # the plan is too broken to correct automatically


def file_sha256(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None
