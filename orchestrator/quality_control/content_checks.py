"""Is the planned content in the file? Small grey pictures and the sound level in three bands are compared with the
planned ranges of the originals.

Every limit is far from what re-encoding, noise and fades do, so only a clear disagreement is an issue. What cannot be
compared makes the check "not run"; what is too short or unclear is handed to a person by name. Neither is a pass.
"""
from __future__ import annotations

import math
import sys
from array import array
from dataclasses import dataclass
from operator import mul
from typing import Iterable, Sequence

from edit_plan.capability import TITLE_CENTERS, caption_center

from .context import Context, NotApplicable, NotRun, Outcome
from .plan_checks import caption_em, text_lines
from .plan_map import Span
from .render_checks import frames_of

GRID = 32                    # cells along the longer side of the frame
MIN_REGION_S = 0.5           # shorter parts are named for a person
MIN_CELLS = 100              # fewer free cells (text over the picture, a small inset) say too little
RATE, STEP = 8000, 160       # sound: 20 ms steps
BANDS = ("lowpass=f=400", "highpass=f=400,lowpass=f=1500", "highpass=f=1500")
CHUNK_S = 10.0
FLOOR = 1.0                  # power of 16-bit samples; below this there is nothing


# ------------------------------------------------------------------ picture
@dataclass(frozen=True)
class Difference:
    correlation: float       # of the two pictures after removing their mean levels
    residual: float          # grey levels (0-255) that a change of brightness and contrast cannot explain

    @property
    def clear(self) -> bool:
        return self.correlation < 0.9 and self.residual > 6


def compare_cells(seen: Sequence[int], planned: Sequence[int]) -> Difference:
    n = len(seen)
    ms, mp = sum(seen) / n, sum(planned) / n
    vs, vp = sum((x - ms) ** 2 for x in seen) / n, sum((x - mp) ** 2 for x in planned) / n
    if vs < 4 and vp < 4:                                  # two flat pictures: only their brightness can differ
        return Difference(1.0 if abs(ms - mp) < 60 else 0.0, abs(ms - mp))
    corr = sum((a - ms) * (b - mp) for a, b in zip(seen, planned)) / n / math.sqrt(vs * vp) if vs and vp else 0.0
    return Difference(corr, math.sqrt(max(vs, vp) * (1 - max(0.0, corr) ** 2)))


class _Pictures:
    """The render's grid frames, and the planned picture of a segment made from its original."""

    def __init__(self, ctx: Context) -> None:
        t = ctx.plan.timeline
        self.ctx, self.w, self.h = ctx, t.width, t.height
        self.gw = GRID if t.width >= t.height else max(2, round(GRID * t.width / t.height))
        self.gh = GRID if t.height > t.width else max(2, round(GRID * t.height / t.width))
        self.size = self.gw * self.gh
        raw = ctx.raw(ctx.path, f"[0:V:0]scale={self.gw}:{self.gh}:flags=area,format=gray[o]", "rawvideo")
        self.frames = [raw[i:i + self.size] for i in range(0, len(raw) - self.size + 1, self.size)]
        self._planned: dict = {}

    def planned(self, span: Span, frame: int) -> tuple[list[bytes], list[int]] | None:
        """(the original's frames around this moment, placed as planned; the cells the picture fills), or None."""
        key = (span.segment.segment_id, frame)
        if key not in self._planned:
            self._planned[key] = self._place(span, frame)
        return self._planned[key]

    def _place(self, span: Span, frame: int):
        src, tf = span.source, span.segment.transform
        zoom, pan, tilt = (tf.zoom_permille / 1000, tf.pan_px, tf.tilt_px) if tf else (1.0, 0, 0)
        k = 320 / max(self.w, self.h)                      # working size; placement errors stay far below one cell
        cw, ch = max(2, round(self.w * k)), max(2, round(self.h * k))
        put = f"overlay=x='(W-w)/2+{pan * k:.3f}':y='(H-h)/2-{tilt * k:.3f}'"
        # below the picture comes a white copy of it: the cells the picture covers
        graph = (f"[0:V:0]scale=iw*sar:ih,setsar=1,split=4[p][q][r][s];"
                 f"[r]scale={cw}:{ch},setsar=1,drawbox=t=fill:color=black[k1];[s]scale={cw}:{ch},setsar=1,"
                 "drawbox=t=fill:color=black[k2];"
                 f"[p]scale=w={cw * zoom:.2f}:h={ch * zoom:.2f}:force_original_aspect_ratio=decrease[pic];"
                 f"[q]scale=w={cw * zoom:.2f}:h={ch * zoom:.2f}:force_original_aspect_ratio=decrease,"
                 "drawbox=t=fill:color=white[area];"
                 f"[k1][pic]{put}[a];[k2][area]{put}[b];[a]scale={self.gw}:{self.gh}:flags=area[c];"
                 f"[b]scale={self.gw}:{self.gh}:flags=area[d];[c][d]vstack,format=gray[o]")
        rate = src.frame_rate.num / src.frame_rate.den
        start = None if src.is_still else max(0.0, float(span.source_time(frame, self.ctx.map.rate)) - 1.5 / rate)
        try:
            raw = self.ctx.raw(src.path, graph, "rawvideo", start_s=start, frames=1 if src.is_still else 3)
        except NotRun:
            return None
        both = 2 * self.size
        shots = [raw[i:i + both] for i in range(0, len(raw) - both + 1, both)]
        if not shots:
            return None
        return [s[:self.size] for s in shots], [i for i, v in enumerate(shots[0][self.size:]) if v > 200]

    def text_rows(self, frame: int) -> list[tuple[range, tuple[str, ...], tuple[str, ...]]]:
        """Rows that planned text may cover at this frame, with room for a renderer that draws it larger."""
        ctx, t, out = self.ctx, self.ctx.plan.timeline, []
        items = [(c.record_in, c.record_in + c.duration_frames, c.text, caption_center(t.width, t.height)[1],
                  caption_em(ctx), (), (c.caption_id,)) for c in ctx.plan.captions]
        items += [(a, b, s.title_text, TITLE_CENTERS[s.title_position][1],
                   ctx.limits.title_size * min(t.width, t.height), (s.segment_id,), ()) for a, b, s in ctx.map.titles]
        for a, b, text, y, em, segments, captions in items:
            if a <= frame < b:
                half = text_lines(ctx, text, em)[0] * ctx.limits.text_line_height_em * em / t.height * 0.75
                out.append((range(max(0, math.floor((1 - y - half) * self.gh)),
                                  min(self.gh, math.ceil((1 - y + half) * self.gh))), segments, captions))
        return out

    def free(self, frame: int, cells: Iterable[int] | None = None) -> list[int]:
        rows = {r for rows, _, _ in self.text_rows(frame) for r in rows}
        return [i for i in (range(self.size) if cells is None else cells) if i // self.gw not in rows]

    def difference(self, frame: int, planned, cells: list[int]) -> Difference:
        """The best match among the original's neighbouring frames."""
        seen = [self.frames[frame][i] for i in cells]
        return min((compare_cells(seen, [p[i] for i in cells]) for p in planned), key=lambda d: d.residual)


def _runs(frames: Iterable[int], join: int = 1) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for f in frames:
        if out and f - out[-1][1] < join:
            out[-1] = (out[-1][0], f + 1)
        else:
            out.append((f, f + 1))
    return out


def picture_content(ctx: Context) -> Outcome:
    if ctx.facts.video is None:
        raise NotRun("the file has no video stream")
    m, pics, cid = ctx.map, _Pictures(ctx), "picture_content"
    last = len(pics.frames)
    out, missing, compared = Outcome(), [], []
    black = {f for x, y in frames_of(ctx, ctx.signal.black) for f in range(x, y)}      # black_frames judges these
    regions: list[list] = []
    for r in m.pictures:
        if regions and regions[-1][1] == r.start and (regions[-1][2] and regions[-1][2].segment) is (r.top and r.top.segment):
            regions[-1][1] = r.end
        else:
            regions.append([r.start, r.end, r.top])
    samples: list[tuple[int, list, list]] = []             # (region number, [(frame, cells, difference)], all planned)
    for n, (a, b, top) in enumerate(regions):
        b = min(b, last)                                   # a short file is reported by frame_count
        if top is None:
            _empty_picture(ctx, pics, out, cid, a, b)
            continue
        sid = top.segment.segment_id
        usable = [f for f in range(a + 1, b - 1) if not any(x <= f < y for x, y in m.mixes)]
        if len(usable) < MIN_REGION_S * float(m.rate):
            out.for_person.append(f"Picture of {sid} at {m.timecode(a)} is too short to be compared with the original.")
            continue
        count = 3 if len(usable) < 10 * m.rate else 5
        frames = [usable[int((i + 0.5) * len(usable) / count)] for i in range(count)]
        # nearly black frames: a detector for wholly black ones misses them when something small is on top
        dark = _runs((f for f in usable if f not in black and _dark(pics, f)), join=6)
        frames += [(x + y) // 2 for x, y in dark[:20]]
        found = []
        for f in frames:
            planned = pics.planned(top, f)
            cells = pics.free(f, planned[1]) if planned else []
            if len(cells) >= MIN_CELLS:
                found.append((f, planned[0], cells, pics.difference(f, planned[0], cells)))
        if not found:
            missing.append(sid)
            continue
        compared.append(sid)
        samples.append((n, found[:count], dark))
        for x, y in dark[:20]:
            hit = next((d for f, _, _, d in found[count:] if x <= f < y), None)
            if hit and hit.clear:
                out.issues.append(ctx.issue("PICTURE_NOT_AS_PLANNED", cid, "the picture is nearly black, the original is "
                                            "not", frames=(x, y), segments=(sid,), confidence=0.9))
    for n, found, _ in samples:
        a, b, top = regions[n]
        bad = [d for _, _, _, d in found if d.clear]
        moved = [f for f, planned, cells, d in found if not d.clear and d.residual > 3 and any(
            pics.difference(f, p2, cells).residual * 3 < d.residual
            for k, other, _ in samples if k != n for _, p2, _, _ in other)]
        if 2 * len(bad) >= len(found) or 2 * len(moved) > len(found):
            why = (f"{len(bad)} of {len(found)} compared frames do not show the planned picture (lowest correlation "
                   f"{min(d.correlation for d in bad):.2f})" if 2 * len(bad) >= len(found) else
                   f"{len(moved)} of {len(found)} compared frames show the picture planned for another place")
            out.issues.append(ctx.issue("PICTURE_NOT_AS_PLANNED", cid, why, frames=(a, b),
                                        segments=(top.segment.segment_id,), confidence=0.9))
        elif bad:
            out.for_person.append(f"Picture of {top.segment.segment_id} at {m.timecode(a)}: {len(bad)} of {len(found)} "
                                  "compared frames differ from the original.")
    _text_visible(ctx, pics, out, cid)
    out.measured.update(compared_segments=compared, not_comparable=missing)
    if missing and not out.issues:
        raise NotRun("the picture could not be compared with the original: " + ", ".join(dict.fromkeys(missing)))
    return out


def _dark(pics: _Pictures, frame: int) -> bool:
    cells = pics.free(frame)
    return bool(cells) and sum(pics.frames[frame][i] < 24 for i in cells) >= 0.9 * len(cells)


def _empty_picture(ctx: Context, pics: _Pictures, out: Outcome, cid: str, a: int, b: int) -> None:
    """Where the plan has no footage the frame is black apart from planned text."""
    inner = range(a + 1, b - 1) if b - a > 2 else range(a, b)
    lit = []
    for f in inner:
        cells = pics.free(f)
        if cells and sum(pics.frames[f][i] > 40 for i in cells) > 0.05 * len(cells):
            lit.append(f)
    for x, y in _runs(lit, join=3):
        out.issues.append(ctx.issue("PICTURE_IN_GAP", cid, "a picture is shown where the plan has none", frames=(x, y),
                                    confidence=0.9))


def _text_visible(ctx: Context, pics: _Pictures, out: Outcome, cid: str) -> None:
    """Planned text must change the picture where it stands, compared with the original without text."""
    m = ctx.map
    items = [(a, b, "segments", s.segment_id) for a, b, s in m.titles]
    items += [(c.record_in, c.record_in + c.duration_frames, "captions", c.caption_id) for c in ctx.plan.captions]
    for a, b, kind, name in items:
        f = (a + b) // 2
        if f >= len(pics.frames):
            continue
        region = next(r for r in m.pictures if r.start <= f < r.end)
        planned = ([bytes(pics.size)], range(pics.size)) if region.top is None else pics.planned(region.top, f)
        rows = next(r for r, segments, captions in pics.text_rows(f) if name in segments + captions)
        band = [i for i in (planned[1] if planned else ()) if i // pics.gw in rows]
        rest = pics.free(f, planned[1]) if planned else []
        if any(x <= f < y for x, y in m.mixes) or not band or len(rest) < MIN_CELLS:
            out.for_person.append(f"Whether the text of {name} at {m.timecode(a)} is visible could not be measured.")
            continue
        seen = pics.frames[f]
        best = min(planned[0], key=lambda p: sum(abs(seen[i] - p[i]) for i in rest))
        noise = sorted(abs(seen[i] - best[i]) for i in rest)[int(0.95 * len(rest))]
        if noise <= 6 and max(abs(seen[i] - best[i]) for i in band) < max(8, 2 * noise):
            out.issues.append(ctx.issue("TEXT_NOT_VISIBLE", cid, "the picture is the original's where the text should be",
                                        frames=(a, b), confidence=0.8, **{kind: (name,)}))


# -------------------------------------------------------------------- sound
def _levels(ctx: Context, path: str, start_s: float | None = None, length_s: float | None = None) -> list[list[float]]:
    """Mean power per 20 ms step, one list per band."""
    n = len(BANDS)
    graph = (f"[0:a:0]aresample={RATE},aformat=channel_layouts=mono:sample_fmts=fltp,asplit={n}"
             + "".join(f"[i{k}]" for k in range(n)) + ";"
             + ";".join(f"[i{k}]{f}[f{k}]" for k, f in enumerate(BANDS)) + ";"
             + "".join(f"[f{k}]" for k in range(n)) + f"amerge=inputs={n},aformat=sample_fmts=s16[o]")
    raw = ctx.raw(path, graph, "s16le", start_s=start_s, length_s=length_s)
    data = array("h")
    data.frombytes(raw[:len(raw) // (2 * n) * 2 * n])
    if sys.byteorder == "big":
        data.byteswap()
    out = []
    for k in range(n):
        band = data[k::n]
        out.append([sum(map(mul, w, w)) / STEP for w in (band[i:i + STEP] for i in range(0, len(band) - STEP + 1, STEP))])
    return out


def _db(power: float, floor: float) -> float:
    return 10 * math.log10(max(power, floor))


@dataclass(frozen=True)
class SoundMatch:
    correlation: float | None    # of the level over time; None = the level is too even to tell
    lag_s: float                 # positive: the render is late
    here: float | None           # correlation without a shift
    colour_db: float             # largest difference between the bands' average levels, overall gain removed


def compare_levels(seen: list[list[float]], planned: list[list[float]], reach: int = 15) -> SoundMatch | None:
    """`seen` starts and ends `reach` steps before and after `planned`, so shifts can be tried. None = no sound planned."""
    n = min(len(planned[0]), len(seen[0]) - 2 * reach)
    top = max((max(b[:n], default=0.0) for b in planned), default=0.0)
    if n < 10 or top <= 100 * FLOOR:
        return None
    floor = top / 1e4                                      # 40 dB below the loudest step nothing matters
    peak = max(max(b) for b in seen)
    want = [[_db(p, floor) for p in b[:n]] for b in planned]
    means = [sum(b) / n for b in want]
    flat = [v - mean for b, mean in zip(want, means) for v in b]
    spread = math.sqrt(sum(v * v for v in flat) / len(flat))

    def at(lag: int) -> float:
        got = []
        for b in seen:
            part = [_db(p, max(peak / 1e4, FLOOR)) for p in b[reach + lag:reach + lag + n]]
            mean = sum(part) / n
            got += [v - mean for v in part]
        power = math.sqrt(sum(v * v for v in got) / len(got))
        return sum(map(mul, flat, got)) / len(got) / (spread * power) if power > 0.01 else 0.0
    colour_want = [_db(sum(b[:n]) / n, top / 1e6) for b in planned]
    colour_seen = [_db(sum(b[reach:reach + n]) / n, max(peak / 1e6, FLOOR / 100)) for b in seen]
    strong = [k for k, v in enumerate(colour_want) if v > max(colour_want) - 25]
    gain = colour_seen[max(strong, key=colour_want.__getitem__)] - max(colour_want)
    colour = max([abs(colour_seen[k] - colour_want[k] - gain) for k in strong]
                 + [colour_seen[k] - gain - max(colour_want) for k in range(len(seen))])
    if spread < 3:
        return SoundMatch(None, 0.0, None, colour)
    scores = {lag: at(lag) for lag in range(-reach, reach + 1)}
    best = max(scores, key=lambda lag: (scores[lag], -abs(lag)))
    return SoundMatch(scores[best], best * STEP / RATE, max(scores[x] for x in range(-3, 4)), colour)


def sound_content(ctx: Context) -> Outcome:
    m, cid, reach = ctx.map, "sound_content", 15
    if not m.audio:
        raise NotApplicable("the plan has no sound")
    if ctx.facts.audio is None:
        raise NotRun("the file has no audio stream")
    render = _levels(ctx, ctx.path)
    pad = [[0.0] * reach + b + [0.0] * (reach + 1) for b in render]
    rate, per_s = float(m.rate), RATE / STEP
    out, missing, compared, late = Outcome(), [], [], []
    for r in m.sounds:
        ids = tuple(s.segment.segment_id for s in r.spans)
        length = (r.end - r.start) / rate
        first = round(r.start / rate * per_s)
        if not r.spans:
            quiet = [sum(b[i] for b in render) for i in range(first + 3, min(round(r.end / rate * per_s) - 3,
                                                                             len(render[0])))]
            loud = sum(p > 32768 ** 2 * 1e-5 for p in quiet)             # -50 dBFS
            if loud >= 5:                                                 # 0.1 s
                out.issues.append(ctx.issue("SOUND_IN_GAP", cid, f"{loud * STEP / RATE:.2f} s of sound where the plan has "
                                            "none", frames=(r.start, r.end), confidence=0.9))
            continue
        if length < MIN_REGION_S:
            out.for_person.append(f"Sound of {', '.join(ids)} at {m.timecode(r.start)} is too short to be compared with "
                                  "the original.")
            continue
        parts = max(1, math.ceil(length / CHUNK_S))
        for k in range(parts):
            a, b = (r.start + (r.end - r.start) * x // parts for x in (k, k + 1))
            planned = _planned_sound(ctx, r.spans, a, b)
            if planned is None:
                missing.append(ids[0])
                continue
            i = round(a / rate * per_s)
            seen = [x[i:i + round((b - a) / rate * per_s) + 2 * reach] for x in pad]
            match = compare_levels(seen, planned, reach)
            if match is None:                              # a recorded pause; the silence check compares those
                continue
            compared.append(ids[0])
            wrong = match.colour_db > 20 or (match.correlation is not None and match.correlation < 0.6)
            if wrong:
                how = (f"the level over time does not follow it (correlation {match.correlation:.2f})"
                       if match.correlation is not None and match.correlation < 0.6 else
                       f"its low, middle and high parts differ by up to {match.colour_db:.0f} dB")
                out.issues.append(ctx.issue("SOUND_NOT_AS_PLANNED", cid, f"the sound is not the planned one: {how}",
                                            frames=(a, b), segments=ids, confidence=0.85))
            elif match.correlation is not None and abs(match.lag_s) > 0.08 and match.here < match.correlation - 0.1:
                late.append((a, b, ids, match.lag_s))
            elif match.correlation is not None and match.correlation < 0.8:
                out.for_person.append(f"Sound of {', '.join(ids)} at {m.timecode(a)} follows the original only roughly "
                                      f"(correlation {match.correlation:.2f}).")
    for a, b, ids, lag in late:
        out.issues.append(ctx.issue("SOUND_SHIFTED", cid, f"the sound is {abs(lag):.2f} s {'late' if lag > 0 else 'early'}",
                                    frames=(a, b), segments=ids, confidence=0.8))
    out.measured.update(compared_segments=sorted(set(compared)), not_comparable=sorted(set(missing)))
    if missing and not out.issues:
        raise NotRun("the sound could not be compared with the original: " + ", ".join(dict.fromkeys(missing)))
    return out


def _planned_sound(ctx: Context, spans: Sequence[Span], a: int, b: int) -> list[list[float]] | None:
    """The originals' levels with the planned gains; powers of different sounds add up."""
    total: list[list[float]] | None = None
    for s in spans:
        try:
            levels = _levels(ctx, s.source.path, float(s.source_time(a, ctx.map.rate)), float((b - a) / ctx.map.rate))
        except NotRun:
            return None
        gain = 10 ** ((s.segment.audio_gain_db or 0) / 10)
        levels = [[p * gain for p in band] for band in levels]
        total = levels if total is None else [[x + y for x, y in zip(p, q)] for p, q in zip(total, levels)]
    return total if total and total[0] else None
