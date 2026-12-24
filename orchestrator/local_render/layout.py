"""Plan -> exact integer schedule. Pure functions, no files and no ffmpeg.

The picture is cut into intervals in which the set of visible pictures does not change. For every timeline frame the
source frame is `first + floor((t - record_in) * source_rate / timeline_rate)`: the source frame on screen at the
start of that timeline frame. The same formula with t outside the segment gives the handle frames of a dissolve.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from edit_plan.frames import half_open, is_exact, timeline_duration, to_rate
from edit_plan.schema import EditPlan, Segment, Transform

from .model import SAMPLE_RATE, RenderError


@dataclass(frozen=True)
class Picture:
    segment_id: str
    source_id: str
    first: int                               # source frame shown at timeline frame `record_in`
    record_in: int
    rate: Fraction                           # of the source
    step: Fraction                           # source frames per timeline frame
    still: bool
    transform: Transform

    def source_frame(self, t: int) -> int:
        return self.first + ((t - self.record_in) * self.step.numerator) // self.step.denominator


@dataclass(frozen=True)
class Layer:
    """One video track's contribution. `blend` is the length of the whole blend, counted from `blend_start`."""
    track_index: int
    kind: str                                # "clip", "dissolve", "dip_out", "dip_in"
    pictures: tuple[Picture, ...]
    blend_start: int = 0
    blend: int = 0


@dataclass(frozen=True)
class Interval:
    start: int
    end: int
    layers: tuple[Layer, ...]                # bottom to top

    @property
    def inputs(self) -> int:
        return sum(len(x.pictures) for x in self.layers)


@dataclass(frozen=True)
class AudioClip:
    segment_id: str
    track_id: str
    source_id: str
    start_s: Fraction                        # position in the source, counted from its first frame
    first_sample: int                        # position on the timeline
    samples: int
    gain_db: int
    fade_in: bool                            # False where the sound simply continues from the previous segment
    fade_out: bool


@dataclass(frozen=True)
class TextItem:
    text: str
    start: int
    end: int
    position: str                            # "caption" or a title position


def sample_at(frame: int, rate: Fraction) -> int:
    """The audio sample at which a timeline frame starts (nearest sample)."""
    return int(Fraction(frame) * SAMPLE_RATE / rate + Fraction(1, 2))


def _span(s: Segment, sources: dict, rate) -> tuple[int, int]:
    first, end = half_open(s)
    return s.record_in, s.record_in + timeline_duration(end - first, to_rate(sources[s.source_id].frame_rate), rate)


def _transitions(plan: EditPlan) -> tuple[dict, dict]:
    segs = {s.segment_id: s for s in plan.segments}
    incoming, outgoing = {}, {}
    for t in plan.transitions:
        if t.kind == "cut":
            continue
        if segs[t.from_segment_id].media == "audio":
            raise RenderError("TRANSITION_ON_AUDIO", f"transition {t.transition_id!r} joins two sound-only segments; "
                                                     f"transitions affect the picture only")
        if t.from_segment_id in outgoing or t.to_segment_id in incoming:
            raise RenderError("TRANSITION_DUPLICATE", f"transition {t.transition_id!r}: this cut already has one")
        outgoing[t.from_segment_id] = incoming[t.to_segment_id] = t
    return incoming, outgoing


def intervals(plan: EditPlan, total: int) -> list[Interval]:
    """Consecutive intervals covering [0, total). An interval without layers is black."""
    rate = to_rate(plan.timeline.frame_rate)
    sources = {s.source_id: s for s in plan.sources}
    index = {t.track_id: t.index for t in plan.tracks}
    incoming, outgoing = _transitions(plan)
    pictures: dict[str, Picture] = {}
    spans: list[tuple[int, int, Layer]] = []
    shown = [s for s in plan.segments if s.purpose != "title" and s.media != "audio"]
    for s in shown:
        src = sources[s.source_id]
        source_rate = to_rate(src.frame_rate).value
        pictures[s.segment_id] = Picture(s.segment_id, s.source_id, half_open(s)[0], s.record_in, source_rate,
                                         source_rate / rate.value, src.is_still,
                                         s.transform or Transform())
    for s in shown:
        pic, track = pictures[s.segment_id], index[s.track_id]
        start, end = _span(s, sources, rate)
        before, after = incoming.get(s.segment_id), outgoing.get(s.segment_id)
        if before is not None:
            start += before.duration_frames // 2
        if after is not None:
            n, cut = after.duration_frames, end
            end -= n - n // 2
            if after.kind == "dissolve":
                spans.append((end, cut + n // 2, Layer(track, "dissolve", (pic, pictures[after.to_segment_id]), end, n)))
            else:
                spans.append((end, cut, Layer(track, "dip_out", (pic,), end, cut - end)))
                spans.append((cut, cut + n // 2, Layer(track, "dip_in", (pictures[after.to_segment_id],), cut, n // 2)))
        spans.append((start, end, Layer(track, "clip", (pic,))))
    spans = [x for x in spans if x[1] > x[0]]
    # Sweep over the boundaries once, so a plan with many hundreds of segments stays cheap.
    edges = sorted({0, total, *(x[0] for x in spans), *(x[1] for x in spans)})
    spans.sort(key=lambda x: x[0])
    out, active, i = [], [], 0
    for a, b in zip(edges, edges[1:]):
        active = [x for x in active if x[1] > a]
        while i < len(spans) and spans[i][0] <= a:
            active.append(spans[i])
            i += 1
        out.append(Interval(a, b, tuple(sorted((x[2] for x in active), key=lambda y: y.track_index))))
    return out


def audio_clips(plan: EditPlan) -> list[AudioClip]:
    """Every audible segment with its exact sample position, ordered by track and time."""
    rate = to_rate(plan.timeline.frame_rate)
    sources = {s.source_id: s for s in plan.sources}
    rows = []
    for s in plan.segments:
        if s.purpose != "title" and s.media != "video":
            rows.append((s.audio_track_id if s.media == "video_audio" else s.track_id, *_span(s, sources, rate), s))
    rows.sort(key=lambda r: (r[0], r[1]))

    def continues(a, b) -> bool:
        x, y = a[3], b[3]
        first, end = half_open(x)
        return (a[0] == b[0] and a[2] == b[1] and x.source_id == y.source_id and end == half_open(y)[0]
                and (x.audio_gain_db or 0) == (y.audio_gain_db or 0)
                and is_exact(end - first, to_rate(sources[x.source_id].frame_rate), rate))

    out = []
    for i, (track, start, end, s) in enumerate(rows):
        at = sample_at(start, rate.value)
        out.append(AudioClip(
            s.segment_id, track, s.source_id, half_open(s)[0] / to_rate(sources[s.source_id].frame_rate).value, at,
            sample_at(end, rate.value) - at, s.audio_gain_db or 0,
            fade_in=not (i and continues(rows[i - 1], rows[i])),
            fade_out=not (i + 1 < len(rows) and continues(rows[i], rows[i + 1]))))
    return out


def text_items(plan: EditPlan) -> list[TextItem]:
    items = [TextItem(s.title_text, s.record_in, s.record_in + s.title_duration_frames, s.title_position)
             for s in plan.segments if s.purpose == "title"]
    items += [TextItem(c.text, c.record_in, c.record_in + c.duration_frames, "caption") for c in plan.captions]
    return sorted(items, key=lambda x: x.start)


def chunks(items: list[Interval], *, max_inputs: int, max_frames: int) -> list[list[Interval]]:
    """Group short neighbours so one ffmpeg process renders several, with a bound on open decoders."""
    out: list[list[Interval]] = []
    for it in items:
        if out and sum(x.inputs for x in out[-1]) + it.inputs <= max_inputs and len(out[-1]) < max_inputs \
                and it.end - out[-1][0].start <= max_frames:
            out[-1].append(it)
        else:
            out.append([it])
    return out
