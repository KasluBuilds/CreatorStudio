"""The plan as a picture-and-sound map: what should be seen and heard at each timeline frame, and from which source.

Built once per report. All ranges are half-open timeline frames; source times are exact Fractions of a second.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from edit_plan import EditPlan, Segment, SourceEntry
from edit_plan.frames import half_open, source_length, timeline_duration, to_rate


@dataclass(frozen=True)
class Span:
    """One segment's picture or sound on the timeline."""
    segment: Segment
    source: SourceEntry
    index: int               # track index; the highest one is on top
    start: int
    end: int

    def source_time(self, frame: int, rate: Fraction) -> Fraction:
        """Seconds into the source file shown or heard at timeline `frame`."""
        first, _ = half_open(self.segment)
        return Fraction(first) / to_rate(self.source.frame_rate).value + Fraction(frame - self.start) / rate


@dataclass(frozen=True)
class PictureRegion:
    start: int
    end: int
    top: Span | None         # None: no footage here, the frame is black (possibly with text on it)
    fades: bool              # inside a planned dip to black


@dataclass(frozen=True)
class SoundRegion:
    start: int
    end: int
    spans: tuple[Span, ...]  # everything audible here, dialogue first


class PlanMap:
    def __init__(self, plan: EditPlan, total_frames: int) -> None:
        self.plan = plan
        self.total = total_frames
        self.rate: Fraction = to_rate(plan.timeline.frame_rate).value
        tracks = {t.track_id: t for t in plan.tracks}
        sources = {s.source_id: s for s in plan.sources}
        self.video: list[Span] = []
        self.audio: list[Span] = []
        self.titles: list[tuple[int, int, Segment]] = []
        for seg in plan.segments:
            if seg.purpose == "title":
                self.titles.append((seg.record_in, seg.record_in + seg.title_duration_frames, seg))
                continue
            src = sources[seg.source_id]
            end = seg.record_in + timeline_duration(source_length(seg), to_rate(src.frame_rate),
                                                    to_rate(plan.timeline.frame_rate))
            if seg.media != "audio":
                self.video.append(Span(seg, src, tracks[seg.track_id].index, seg.record_in, end))
            if seg.media != "video":
                track = seg.track_id if seg.media == "audio" else seg.audio_track_id
                self.audio.append(Span(seg, src, tracks[track].index, seg.record_in, end))
        ends = {s.segment.segment_id: s.end for s in self.video}
        # every frame that shows two pictures or a fade; the dips among them are dark
        self.mixes = [(ends[t.from_segment_id] - (t.duration_frames - t.duration_frames // 2),
                       ends[t.from_segment_id] + t.duration_frames // 2)
                      for t in plan.transitions if t.kind != "cut" and t.from_segment_id in ends]
        self.dips = [(ends[t.from_segment_id] - (t.duration_frames - t.duration_frames // 2),
                      ends[t.from_segment_id] + t.duration_frames // 2)
                     for t in plan.transitions if t.kind == "dip_to_black" and t.from_segment_id in ends]
        self.pictures = self._pictures()
        self.sounds = self._sounds()

    @property
    def has_picture(self) -> bool:
        return bool(self.video or self.titles or self.plan.captions)

    def _edges(self, *ranges) -> list[tuple[int, int]]:
        points = {0, self.total} | {p for r in ranges for a, b in r for p in (a, b)}
        ordered = sorted(p for p in points if 0 <= p <= self.total)
        return list(zip(ordered, ordered[1:]))

    def _pictures(self) -> list[PictureRegion]:
        out = []
        for a, b in self._edges([(s.start, s.end) for s in self.video], self.dips):
            here = [s for s in self.video if s.start <= a and b <= s.end]
            out.append(PictureRegion(a, b, max(here, key=lambda s: s.index, default=None),
                                     any(x <= a and b <= y for x, y in self.dips)))
        return out

    def _sounds(self) -> list[SoundRegion]:
        out = []
        for a, b in self._edges([(s.start, s.end) for s in self.audio]):
            here = sorted((s for s in self.audio if s.start <= a and b <= s.end),
                          key=lambda s: (s.segment.purpose != "dialogue", s.index))
            out.append(SoundRegion(a, b, tuple(here)))
        return out

    def shots(self) -> list[tuple[int, int, Span]]:
        """Runs of one visible shot. A cut that continues the same source without a jump is not a new shot."""
        out: list[tuple[int, int, Span]] = []
        for r in self.pictures:
            if r.top is None:
                continue
            if out and out[-1][1] == r.start:
                a, _, prev = out[-1]
                same = prev.segment.segment_id == r.top.segment.segment_id
                follows = (prev.source.source_id == r.top.source.source_id
                           and prev.source_time(r.start, self.rate) == r.top.source_time(r.start, self.rate))
                if same or follows:
                    out[-1] = (a, r.end, r.top)
                    continue
            out.append((r.start, r.end, r.top))
        return out

    def timecode(self, frame: int) -> str:
        """Position in the file as HH:MM:SS.mmm, what a player shows."""
        ms = round(Fraction(frame) / self.rate * 1000)
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"
