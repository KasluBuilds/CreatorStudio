"""Read the timeline back and compare it with the plan. Reads only.

`done` names the finished requests: with all of them the whole plan is compared; on resume only the finished part is,
which is how a lost, moved or foreign item is found before anything is added on top of it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Collection, Optional

from resolve_executor import operations as ops
from resolve_executor.errors import AdapterError
from resolve_executor.executor import TOLERANCE, Executor
from resolve_executor.timebase import TimebaseError, parse_rate
from resolve_executor.validation import normalise

from edit_plan.frames import to_rate

from .prepare import ExpectedItem, Prepared

TRANSFORM_KEYS = ("ZoomX", "ZoomY", "Pan", "Tilt")
# No plan sets these, so every picture must have Resolve's defaults.
UNTOUCHED = {"RotationAngle": 0.0, "Opacity": 100.0, "CropLeft": 0.0, "CropRight": 0.0, "CropTop": 0.0, "CropBottom": 0.0}
READBACK_LIMITS = (
    "the source start of an audio item for which Resolve returns none (named in the notice AUDIO_START_UNREADABLE)",
    "source end frame (Resolve's readback of it is unreliable; the item length is compared instead)",
    "size and position of titles and captions (only text, track, start and end are read)",
    "whether video and audio parts are linked (they are not)",
    "clip enabled/disabled, flip, crop softness, 3D rotation, colour, Fusion effects, audio level, transitions",
    "the pixels and the sound: only a render checked by quality_control can show those",
)


@dataclass(frozen=True)
class Difference:
    code: str
    item: Optional[str]          # the plan item, or None for something the plan does not contain
    expected: Any
    actual: Any

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "item": self.item, "expected": self.expected, "actual": self.actual}


class ReadbackError(Exception):
    """The timeline could not be read, so nothing is proven either way."""


def _rate_equal(text: Any, rate: Any) -> bool:
    try:
        return parse_rate(str(text)) == rate
    except TimebaseError:
        return False


def _close(a: Any, b: float) -> bool:
    return isinstance(a, (int, float)) and not isinstance(a, bool) and abs(a - b) <= TOLERANCE


def _place(kind: str, index: int, item: dict[str, Any]) -> dict[str, Any]:
    return {"track": f"{kind}{index}", "start": item.get("start"), "end": item.get("end"), "name": item.get("name")}


def read_back(ex: Executor, prep: Prepared, done: Collection[str], unread: set[str]) -> list[Difference]:
    """Every difference between the finished requests in `done` and what Resolve reports. Audio items whose source start
    Resolve does not return are added to `unread`."""
    name = prep.plan.timeline.name
    project = ex.execute(ops.InspectProject("readback:project"))
    if not project.ok:
        raise ReadbackError(project.message)
    if name not in project.evidence["timelines"]:
        return [Difference("TIMELINE_MISSING", "timeline", name, None)]
    snap = ex.execute(ops.InspectTimeline("readback:timeline", timeline=name))
    if not snap.ok:
        raise ReadbackError(snap.message)
    media = project.evidence["media"]
    out: list[Difference] = []
    if f"{prep.prefix}:imp:media" in done:
        out += _media(prep, media)
    items = [i for i in prep.items if i.key in done]
    out += _timeline(prep, done, items, snap.evidence["timeline"])
    try:
        out += _items(ex, name, done, items, snap.evidence["tracks"], {m["id"]: m.get("path") or "" for m in media}, unread)
    except AdapterError as exc:
        raise ReadbackError(exc.message) from exc
    out += _markers(prep, done, snap.evidence["markers"])
    return out


def _media(prep: Prepared, pool: list[dict[str, Any]]) -> list[Difference]:
    """Each used file once in the pool, at the rate the plan was calculated with (another rate moves every cut)."""
    out = []
    used = {s.source_id for s in prep.plan.segments if s.source_id is not None}
    for src in prep.plan.sources:
        if src.source_id not in used:
            continue
        found = [m for m in pool if m.get("path") and normalise(m["path"]) == normalise(src.path)]
        where = f"sources/{src.source_id}"
        if len(found) != 1:
            out.append(Difference("MEDIA_POOL_COUNT", where, 1, len(found)))
        elif not _rate_equal(found[0].get("fps"), to_rate(src.frame_rate)):
            out.append(Difference("MEDIA_RATE", where, str(to_rate(src.frame_rate)), found[0].get("fps")))
    return out


def _timeline(prep: Prepared, done: Collection[str], items: list[ExpectedItem], info: dict[str, Any]) -> list[Difference]:
    t, out = prep.plan.timeline, []
    if not _rate_equal(info.get("frame_rate"), prep.rate):
        out.append(Difference("TIMELINE_RATE", "timeline", str(prep.rate), info.get("frame_rate")))
    wanted = [("width", t.width), ("height", t.height), ("start_frame", prep.base), ("start_timecode", t.start_timecode)]
    if items:
        wanted.append(("end_frame", max(i.end for i in items)))
    out += [Difference(f"TIMELINE_{k.upper()}", "timeline", v, info.get(k)) for k, v in wanted if info.get(k) != v]
    for kind in ("video", "audio", "subtitle"):
        want = 0 if kind == "subtitle" else 1 + sum(k.startswith(f"{prep.prefix}:trk:{kind}") for k in done)
        got = info["track_counts"].get(kind, 0)
        if got != want:
            out.append(Difference("TRACK_COUNT", f"tracks/{kind}", want, got))
    return out


def _items(ex: Executor, name: str, done: Collection[str], items: list[ExpectedItem],
           tracks: dict[str, list[dict[str, Any]]], paths: dict[Any, str], unread: set[str]) -> list[Difference]:
    out: list[Difference] = []
    left = {track: list(found) for track, found in tracks.items()}
    for want in items:
        track = f"{want.track_kind}{want.track_index}"
        got = next((x for x in left.get(track, []) if x.get("start") == want.start), None)
        if got is None:
            out.append(Difference("ITEM_MISSING", want.item, {"track": track, "start": want.start, "end": want.end}, None))
            continue
        left[track].remove(got)
        if got.get("end") != want.end:
            out.append(Difference("ITEM_END", want.item, want.end, got.get("end")))
        path = paths.get(got.get("media_id"))
        if want.path is None:
            # A title is a nested timeline: a pool item without a file.
            if path != "":
                out.append(Difference("ITEM_MEDIA", want.item, "a title", path))
            else:
                text = ex.adapter.title_text(name, want.track_index, want.start)
                if text != want.text:
                    out.append(Difference("TITLE_TEXT", want.item, want.text, text))
            continue
        if not path or normalise(path) != normalise(want.path):
            out.append(Difference("ITEM_MEDIA", want.item, want.path, path))
        if want.track_kind == "audio" and got.get("source_start") is None:
            unread.add(want.item)
        elif got.get("source_start") != want.source_start:
            out.append(Difference("ITEM_SOURCE_START", want.item, want.source_start, got.get("source_start")))
        if want.track_kind != "video":
            continue
        if want.transform_key is None or want.transform_key in done:
            zoom, pan, tilt = want.transform
            expect = {**dict(zip(TRANSFORM_KEYS, (zoom, zoom, pan, tilt))), **UNTOUCHED}
            props = ex.adapter.item_properties(name, "video", want.track_index, want.start, tuple(expect))
            if not all(_close(props.get(k), v) for k, v in expect.items()):
                out.append(Difference("ITEM_TRANSFORM", want.item, expect, props))
    for track, extra in left.items():
        kind, index = track.rstrip("0123456789"), int(track.lstrip("abcdefghijklmnopqrstuvwxyz"))
        out += [Difference("ITEM_UNEXPECTED", None, None, _place(kind, index, x)) for x in extra]
    return out


def _markers(prep: Prepared, done: Collection[str], found: dict[str, dict[str, Any]]) -> list[Difference]:
    out, left = [], dict(found)
    for m in prep.plan.markers:
        if f"{prep.prefix}:mrk:{m.marker_id}" not in done:
            continue
        want = {"color": m.color, "name": m.name, "note": m.note, "duration": m.duration_frames}
        got = left.pop(str(m.frame), None)
        if got is None:
            out.append(Difference("MARKER_MISSING", f"markers/{m.marker_id}", {"frame": m.frame, **want}, None))
        elif any(got.get(k) != v for k, v in want.items()):
            out.append(Difference("MARKER", f"markers/{m.marker_id}", want, {k: got.get(k) for k in want}))
    return out + [Difference("MARKER_UNEXPECTED", None, None, {"frame": f, **m}) for f, m in left.items()]
