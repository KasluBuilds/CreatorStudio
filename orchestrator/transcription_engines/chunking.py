"""Where to cut a recording before recognition.

Whisper looks at 30 seconds at a time. The ffmpeg filter fills a fixed-length queue and cuts wherever it is full, also in
the middle of a word; the word is then lost or replaced by an invented one (measured, see README). So the cuts are planned
here from the measured level: in the middle of a pause, and at the quietest moment only when there is no pause.
Nothing is ever left out: the chunks cover the whole recording, because a quiet aside is still the creator speaking.
"""
from __future__ import annotations

from dataclasses import dataclass

from media_analysis.audio_analysis import AudioAnalysis

from .errors import EngineError

MIN_CHUNK_S = 1.0
QUIET_EDGE_S = 0.3        # part of a long pause left with the speech beside it, so soft word endings are not cut


@dataclass(frozen=True)
class Chunk:
    start_s: float
    end_s: float
    kind: str             # "speech_possible" | "long_quiet" (a pause isolated so that it cannot disturb its neighbours)
    end_cut: str          # "pause" | "forced" (no pause available: a word may be cut) | "end"

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def _best_cut(analysis: AudioAnalysis, lo: float, hi: float) -> tuple[float, str]:
    """The middle of the longest pause within [lo, hi] (the later one if equal), else the quietest window."""
    best = None
    for g in analysis.gaps:
        a, b = max(lo, g.start_s), min(hi, g.end_s)
        if b - a >= 0.1 and (best is None or b - a >= best[0] - 1e-9):
            best = (b - a, (a + b) / 2)
    if best:
        return best[1], "pause"
    inside = [w for w in analysis.windows if w.start_s >= lo and w.end_s <= hi]
    if not inside:
        return hi, "forced"
    w = min(inside, key=lambda x: (x.rms_dbfs, -x.start_s))
    return (w.start_s + w.end_s) / 2, "forced"


def plan_chunks(analysis: AudioAnalysis, max_chunk_s: float = 28.0, isolate_quiet_s: float | None = 3.0) -> list[Chunk]:
    """Consecutive chunks covering [0, duration], none longer than `max_chunk_s`."""
    if not 5.0 <= max_chunk_s <= 29.0:
        raise EngineError("BAD_SETTING", "max_chunk_s must be within 5..29 (Whisper works on 30 s windows)")
    if isolate_quiet_s is not None and isolate_quiet_s < 2.0:
        raise EngineError("BAD_SETTING", "isolate_quiet_s must be at least 2, or None")
    duration = analysis.duration_s
    spans, pos = [], 0.0
    if isolate_quiet_s is not None:
        for g in analysis.gaps:
            if g.duration_s < isolate_quiet_s:
                continue
            a = 0.0 if g.start_s <= 0 else g.start_s + QUIET_EDGE_S
            b = duration if g.end_s >= duration - 1e-6 else g.end_s - QUIET_EDGE_S
            if a > pos:
                spans.append((pos, a, "speech_possible"))
            spans.append((a, b, "long_quiet"))
            pos = b
    if pos < duration:
        spans.append((pos, duration, "speech_possible"))

    out: list[Chunk] = []
    for a, b, kind in spans:
        while b - a > max_chunk_s:
            cut, how = _best_cut(analysis, a + max_chunk_s / 2, min(a + max_chunk_s, b - MIN_CHUNK_S))
            out.append(Chunk(round(a, 3), round(cut, 3), kind, how))
            a = cut
        out.append(Chunk(round(a, 3), round(b, 3), kind, "end" if b >= duration else "pause"))
    return out
