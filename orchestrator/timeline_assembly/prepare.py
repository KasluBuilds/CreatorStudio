"""The gate and the work list: everything that can be decided before Resolve is contacted.

`prepare` validates the plan, maps it to executor requests, orders them in groups and runs the executor's own request
validation with the REAL policy (media roots, files on disk), so a plan that cannot be built is refused before the
first change instead of half way through. It never contacts Resolve and never writes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional, Sequence

from edit_plan import EditPlan, PlanNotExecutable, to_executor_requests, validate_plan
from edit_plan.frames import half_open, start_frame, timeline_duration, to_rate
from resolve_executor import operations as ops
from resolve_executor.timebase import FrameRate
from resolve_executor.validation import Policy, validate

# Build order. Markers come after everything that has a length: the executor refuses a marker past the timeline end.
GROUPS = ("project", "timeline", "tracks", "media", "segments", "transforms", "titles", "markers")
_GROUP_OF = {ops.CreateTimeline: "timeline", ops.AddTrack: "tracks", ops.ImportMedia: "media",
             ops.AppendSegment: "segments", ops.SetTransform: "transforms", ops.PlaceTitle: "titles",
             ops.AddMarker: "markers"}
# The middle part of an idempotency key ("<plan id>:seg:<item id>") -> where the item lives in the plan.
_PLAN_PART = {"tl": "timeline", "trk": "tracks", "imp": "sources", "seg": "segments", "ttl": "segments",
              "xfm": "segments", "cap": "captions", "mrk": "markers", "rnd": "exports", "prj": "project", "sav": "save"}
# A Text+ title is 5 s long by default and the executor cannot make it longer (RESOLVE_INTEGRATION.md).
TITLE_SECONDS = 5


@dataclass(frozen=True)
class Step:
    group: str
    item: str                    # the plan item it serves, e.g. "segments/s1"
    op: ops.Operation

    @property
    def key(self) -> str:
        return self.op.idempotency_key


@dataclass(frozen=True)
class ExpectedItem:
    """One clip or title the finished timeline must hold. Derived from the plan itself, not from the requests, so the
    readback also checks the mapping."""
    item: str
    key: str
    track_kind: str
    track_index: int
    start: int                   # absolute timeline frames, half-open
    end: int
    path: Optional[str] = None   # source file; None for a title
    source_start: Optional[int] = None
    text: Optional[str] = None   # titles only
    transform: Optional[tuple[float, float, float]] = None      # (zoom, pan, tilt) of a picture; identity if unstated
    transform_key: Optional[str] = None                         # the request that sets it; None = stays at identity


@dataclass(frozen=True)
class Prepared:
    plan: EditPlan
    plan_hash: str
    project_name: str
    rate: FrameRate
    base: int                    # absolute frame of the timeline start
    steps: tuple[Step, ...]
    renders: tuple[Step, ...]
    items: tuple[ExpectedItem, ...]
    total_frames: int
    policy: Policy
    notices: tuple[dict[str, Any], ...]


def problem(code: str, message: str, item: Optional[str] = None) -> dict[str, Any]:
    return {"code": code, "item": item, "message": message}


def item_of(key: str) -> str:
    _, part, name = key.split(":")[:3]
    where = _PLAN_PART.get(part, part)
    return where if where in ("timeline", "sources", "project") else f"{where}/{name}"


def title_parts(duration: int, longest: int) -> list[tuple[int, int]]:
    """(offset, length) of the consecutive titles that together last `duration`, as equal as possible."""
    n = max(1, -(-duration // longest))
    out, at = [], 0
    for i in range(n):
        length = duration // n + (1 if i < duration % n else 0)
        out.append((at, length))
        at += length
    return out


def part_key(key: str, i: int, count: int) -> str:
    return key if count == 1 else f"{key}:p{i + 1}"


def _transform(segment: Any) -> tuple[float, float, float]:
    t = segment.transform
    return (1.0, 0.0, 0.0) if t is None else (t.zoom_permille / 1000, float(t.pan_px), float(t.tilt_px))


def expected_items(plan: EditPlan) -> tuple[ExpectedItem, ...]:
    rate = to_rate(plan.timeline.frame_rate)
    base = start_frame(plan.timeline.start_timecode, rate)
    index = {t.track_id: t.index for t in plan.tracks}
    sources = {s.source_id: s for s in plan.sources}
    pid, longest = plan.meta.plan_id, TITLE_SECONDS * rate.nominal
    out: list[ExpectedItem] = []

    def title(where: str, key: str, track_id: str, record_in: int, duration: int, text: str) -> None:
        parts = title_parts(duration, longest)
        for i, (offset, length) in enumerate(parts):
            at = base + record_in + offset
            out.append(ExpectedItem(where, part_key(key, i, len(parts)), "video", index[track_id], at, at + length,
                                    text=text))

    for s in plan.segments:
        where = f"segments/{s.segment_id}"
        if s.purpose == "title":
            title(where, f"{pid}:ttl:{s.segment_id}", s.track_id, s.record_in, s.title_duration_frames, s.title_text)
            continue
        src = sources[s.source_id]
        first, end = half_open(s)
        at = base + s.record_in
        stop = at + timeline_duration(end - first, to_rate(src.frame_rate), rate)
        key = f"{pid}:seg:{s.segment_id}"
        if s.media != "audio":
            out.append(ExpectedItem(where, key, "video", index[s.track_id], at, stop, src.path, first,
                                    transform=_transform(s),
                                    transform_key=f"{pid}:xfm:{s.segment_id}" if s.transform is not None else None))
        if s.media != "video":
            track = s.track_id if s.media == "audio" else s.audio_track_id
            out.append(ExpectedItem(where, key, "audio", index[track], at, stop, src.path, first))
    for c in plan.captions:
        title(f"captions/{c.caption_id}", f"{pid}:cap:{c.caption_id}", c.track_id, c.record_in, c.duration_frames, c.text)
    return tuple(out)


def _split_titles(op: ops.Operation, rate: FrameRate, digest: str) -> list[ops.Operation]:
    """A title longer than Text+ allows becomes consecutive titles with the same text (no visible seam: Text+ is
    static). The op_id carries the plan hash because the executor names the nested title timeline after it, and a
    revised plan in the same project must not collide with the titles of the earlier one."""
    if not isinstance(op, ops.PlaceTitle):
        return [op]
    parts = title_parts(op.duration, TITLE_SECONDS * rate.nominal)
    out: list[ops.Operation] = []
    for i, (offset, length) in enumerate(parts):
        key = part_key(op.idempotency_key, i, len(parts))
        out.append(replace(op, op_id=f"{digest[:8]}.{key}", idempotency_key=key,
                           record_frame=op.record_frame + offset, duration=length))
    return out


def prepare(plan: Any, *, project_name: str, media_roots: Sequence[str], output_roots: Sequence[str] = (),
            transcript: Optional[Mapping[str, Any]] = None, create_project: bool = False,
            ) -> tuple[Optional[Prepared], list[dict[str, Any]]]:
    """(the work list, []) or (None, the reasons it is refused). Nothing is sent and nothing is written."""
    if not isinstance(plan, EditPlan):
        return None, [problem("PLAN_INVALID", "an edit_plan.EditPlan is required")]
    if not isinstance(project_name, str) or not project_name.strip():
        return None, [problem("PROJECT_NAME_INVALID", "the Resolve project must be named")]
    report = validate_plan(plan, export_allowlist=tuple(output_roots), transcript=transcript, backend="resolve")
    if not report.ok:
        return None, [problem(i.code, i.message, i.path) for i in report.errors]
    if report.plan_hash is None:
        return None, [problem("PLAN_NOT_HASHABLE", "the plan cannot be hashed, so its state cannot be bound to it")]
    try:
        requests = to_executor_requests(plan, export_allowlist=tuple(output_roots), transcript=transcript)
    except PlanNotExecutable as exc:
        return None, [problem(i.code, i.message, i.path) for i in exc.report.errors]

    rate, digest, pid = to_rate(plan.timeline.frame_rate), report.plan_hash, plan.meta.plan_id
    notices = [problem(i.code, i.message, i.path) for i in report.warnings]
    by_group: dict[str, list[Step]] = {g: [] for g in GROUPS}
    renders: list[Step] = []
    if create_project:
        key = f"{pid}:prj:create"
        by_group["project"].append(Step("project", "project",
                                        ops.CreateProject(key, name=project_name, idempotency_key=key)))
    for op in requests:
        if isinstance(op, ops.RenderTimeline):
            renders.append(Step("render", item_of(op.idempotency_key), op))
            continue
        group = _GROUP_OF.get(type(op))
        if group is None:
            return None, [problem("OPERATION_NOT_HANDLED", f"assembly has no step for the request {op.KIND!r}")]
        parts = _split_titles(op, rate, digest)
        if len(parts) > 1:
            notices.append(problem("TITLE_SPLIT", f"{op.duration} frames is longer than one Text+ title "
                                   f"({TITLE_SECONDS} s); placed as {len(parts)} consecutive titles with the same text",
                                   item_of(op.idempotency_key)))
        by_group[group] += [Step(group, item_of(p.idempotency_key), p) for p in parts]
    by_group["titles"].sort(key=lambda s: s.op.record_frame)

    # The readback compares what `expected_items` says. A request it does not know about would be built and never
    # checked, so the two views of the plan must name exactly the same work.
    items = expected_items(plan)
    known = {i.key for i in items} | {i.transform_key for i in items if i.transform_key}
    known |= {f"{pid}:mrk:{m.marker_id}" for m in plan.markers} | {f"{pid}:tl:create"}
    known |= {f"{pid}:trk:{k}{n}" for k in ("video", "audio")
              for n in range(2, max([t.index for t in plan.tracks if t.kind == k], default=1) + 1)}
    if any(i.path for i in items):
        known.add(f"{pid}:imp:media")
    mapped = {s.key for g, steps in by_group.items() if g != "project" for s in steps}
    if mapped != known:
        return None, [problem("MAPPING_MISMATCH", "requests and readback expectations differ: "
                              + ", ".join(sorted(mapped ^ known)))]

    steps: list[Step] = []
    for group in GROUPS:
        if by_group[group]:
            key = f"{pid}:sav:{group}"
            steps += by_group[group] + [Step(group, f"save/{group}", ops.SaveProject(key, idempotency_key=key))]
    policy = Policy(allowed_media_roots=tuple(media_roots), allowed_output_roots=tuple(output_roots))
    problems = [problem("REQUEST_REFUSED", f"{s.op.KIND}: {p}", s.item) for s in steps for p in validate(s.op, policy)]
    if problems:
        return None, problems
    linked = [s.segment_id for s in plan.segments if s.purpose != "title" and s.media == "video_audio"]
    if linked:
        notices.append(problem("AV_NOT_LINKED", "video and audio of these segments are placed in sync but are not "
                               "linked clips; moving one by hand does not move the other: " + ", ".join(linked)))
    return Prepared(plan, digest, project_name, rate, start_frame(plan.timeline.start_timecode, rate), tuple(steps),
                    tuple(renders), items, report.total_duration_frames, policy, tuple(notices)), []


def source_dirs(plan: EditPlan) -> tuple[str, ...]:
    return tuple(dict.fromkeys(os.path.dirname(s.path) for s in plan.sources))
