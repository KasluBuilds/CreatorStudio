"""Small, targeted corrections: (plan, issue) -> a changed plan, or None when no safe change exists.

`propose` is the only way a correction is used. It refuses a change that alters, removes or reorders dialogue, touches
caption words, or gives the plan a validation error it did not have, whatever the corrector says it did. An issue is
marked `auto_correction_safe` only when `propose` returned a concrete change for this plan and this backend.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping

from edit_plan import EditPlan, validate_plan
from edit_plan.validate import GAIN_RANGE

from .plan_map import PlanMap
from .report import Issue
from .rules import RULES


@dataclass(frozen=True)
class Correction:
    corrector: str
    issue_id: str
    description: str
    changes: tuple[dict[str, Any], ...]      # {"item", "field", "before", "after"}
    plan: EditPlan

    @property
    def fingerprint(self) -> str:
        """The same change of the same values. Used so that a change that did not help is never tried again."""
        text = json.dumps([self.corrector, self.changes], sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    @property
    def items(self) -> frozenset[str]:
        return frozenset(c["item"] for c in self.changes)

    def to_dict(self) -> dict[str, Any]:
        return {"corrector": self.corrector, "issue_id": self.issue_id, "description": self.description,
                "changes": [dict(c) for c in self.changes], "fingerprint": self.fingerprint}


Corrector = Callable[[EditPlan, Issue], "Correction | None"]


def _change(item: str, name: str, before: Any, after: Any) -> dict[str, Any]:
    return {"item": item, "field": name, "before": before, "after": after}


def _map(plan: EditPlan) -> PlanMap:
    return PlanMap(plan, validate_plan(plan, backend="local").total_duration_frames)


def _set_caption_length(plan: EditPlan, issue: Issue, name: str, caption, frames: int, text: str) -> Correction:
    captions = tuple(replace(c, duration_frames=frames) if c.caption_id == caption.caption_id else c
                     for c in plan.captions)
    return Correction(name, issue.issue_id, text, (_change(f"caption {caption.caption_id}", "duration_frames",
                                                           caption.duration_frames, frames),),
                      replace(plan, captions=captions))


def extend_caption(plan: EditPlan, issue: Issue) -> Correction | None:
    """Let a caption stay longer, into empty space only: up to the next text, not past the end of the
    picture and not long after its words."""
    c = next(c for c in plan.captions if c.caption_id == issue.caption_ids[0])
    m = _map(plan)
    limits = [max((s.end for s in m.video), default=0)]
    limits += [o.record_in for o in plan.captions if o.caption_id != c.caption_id and o.record_in >= c.record_in]
    limits += [a for a, _, s in m.titles if s.track_id == c.track_id and a >= c.record_in]
    limits += [s.start for s in m.video if s.segment.track_id == c.track_id and s.start >= c.record_in]
    if issue.data["latest_end"] is not None:
        limits.append(issue.data["latest_end"])
    frames = min(issue.data["want_frames"], min(limits) - c.record_in)
    if frames < issue.data["least_frames"] or frames <= c.duration_frames:
        return None
    return _set_caption_length(plan, issue, "extend_caption", c, frames,
                               f"caption {c.caption_id} stays {frames - c.duration_frames} frame(s) longer")


def trim_caption_overlap(plan: EditPlan, issue: Issue) -> Correction | None:
    """End the earlier caption where the next one starts, when the overlap is small and it stays readable."""
    first, second = (next(c for c in plan.captions if c.caption_id == i) for i in issue.caption_ids)
    over, frames = first.record_in + first.duration_frames - second.record_in, second.record_in - first.record_in
    if not 0 < over <= issue.data["max_frames"] or frames < max(1, issue.data["least_frames"]):
        return None
    return _set_caption_length(plan, issue, "trim_caption_overlap", first, frames,
                               f"caption {first.caption_id} ends {over} frame(s) earlier")


def close_short_gap(plan: EditPlan, issue: Issue) -> Correction | None:
    """Move everything after the hole up by its length. Refused when speech runs across the hole, because the picture
    after it would then move against its sound."""
    a, b = issue.data["start"], issue.data["end"]
    m, shift = _map(plan), b - a
    if any(s.segment.purpose == "dialogue" and s.start < b and a < s.end for s in m.audio + m.video):
        return None
    changes: list[dict[str, Any]] = []

    def move(items, id_name: str, field_name: str, label: str):
        out = []
        for x in items:
            at = getattr(x, field_name)
            if at >= b:
                changes.append(_change(f"{label} {getattr(x, id_name)}", field_name, at, at - shift))
                x = replace(x, **{field_name: at - shift})
            out.append(x)
        return tuple(out)
    moved = replace(plan, segments=move(plan.segments, "segment_id", "record_in", "segment"),
                    captions=move(plan.captions, "caption_id", "record_in", "caption"),
                    markers=move(plan.markers, "marker_id", "frame", "marker"))
    # the planned length is derived from the items, so it follows them
    new_total = validate_plan(moved, backend="local").total_duration_frames
    expectations = []
    for q in plan.qc_expectations:
        if q.kind == "total_duration_frames" and q.expected.get("frames") == m.total != new_total:
            changes.append(_change(f"expectation {q.qc_id}", "frames", m.total, new_total))
            q = replace(q, expected={**q.expected, "frames": new_total})
        expectations.append(q)
    return Correction("close_short_gap", issue.issue_id, f"everything after frame {a} moves up by {shift} frame(s)",
                      tuple(changes), replace(moved, qc_expectations=tuple(expectations)))


def lower_gain(plan: EditPlan, issue: Issue) -> Correction | None:
    down, ids = issue.data["gain_down_db"], set(issue.data["segments"])
    changes, segments = [], []
    for s in plan.segments:
        if s.segment_id in ids:
            before = s.audio_gain_db or 0
            after = max(GAIN_RANGE[0], before - down)
            if after < before:
                changes.append(_change(f"segment {s.segment_id}", "audio_gain_db", s.audio_gain_db, after))
                s = replace(s, audio_gain_db=after)
        segments.append(s)
    if not changes:
        return None
    return Correction("lower_gain", issue.issue_id, f"{', '.join(sorted(ids))}: {down} dB quieter", tuple(changes),
                      replace(plan, segments=tuple(segments)))


CORRECTORS: Mapping[str, Corrector] = {f.__name__: f for f in (extend_caption, trim_caption_overlap, close_short_gap,
                                                               lower_gain)}


def spoken_content(plan: EditPlan) -> tuple:
    """What no correction may change: which recorded ranges are heard in which order, and every caption's words."""
    dialogue = sorted((s for s in plan.segments if s.purpose == "dialogue"), key=lambda s: (s.record_in, s.segment_id))
    return (tuple((s.segment_id, s.source_id, s.source_in, s.source_out, s.range_convention, s.media, s.speaker)
                  for s in dialogue),
            tuple((c.caption_id, c.text, c.transcript_ref) for c in plan.captions))


def _errors(plan: EditPlan, backend: str) -> set[tuple[str, str]]:
    # exports are judged against the caller's allowlist, which is not known here and which no corrector touches
    return {(e.code, e.path) for e in validate_plan(plan, backend=backend).errors if e.code != "EXPORT_NOT_ALLOWLISTED"}


def propose(plan: EditPlan, issue: Issue, backend: str,
            correctors: Mapping[str, Corrector] | None = None) -> Correction | None:
    """The permitted correction for `issue` on `plan`, or None."""
    corrector = (CORRECTORS if correctors is None else correctors).get(RULES[issue.code].corrector or "")
    if corrector is None:
        return None
    correction = corrector(plan, issue)
    if (correction is None or not correction.changes or correction.plan == plan
            or spoken_content(correction.plan) != spoken_content(plan)
            or _errors(correction.plan, backend) - _errors(plan, backend)):
        return None
    return correction
