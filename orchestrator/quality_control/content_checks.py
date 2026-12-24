"""Is the planned content in the file? Small grey pictures and the sound level in three bands are compared with the
planned ranges of the originals.

Every limit is far from what re-encoding, noise and fades do, so only a clear disagreement is an issue. What cannot be
compared makes the check "not run"; what is too short or unclear is handed to a person by name. Neither is a pass.
"""
from __future__ import annotations

import math
import sys
import tempfile
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from operator import mul
from pathlib import Path
from typing import Any, Iterable, Sequence

from edit_plan.capability import TITLE_CENTERS, caption_center

from .context import Context, NotApplicable, NotRun, Outcome
from .plan_checks import caption_em, text_lines
from .plan_map import Span
from .render_checks import frames_of

GRID = 32                    # cells along the longer side of the frame
FINE = 480                   # shorter side, in pixels, where letters and thin lines must stay visible
WORKERS = 4                  # ffmpeg processes at a time; each decodes a few frames or seconds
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


# Fine detail per cell: a mean hides it (white letters with a black outline average to grey)
_DETAIL = ("scale=w=480:h=480:force_original_aspect_ratio=increase:force_divisible_by=2,format=gray,split[x][y];"
           "[y]gblur=sigma=2[z];[x][z]blend=all_mode=difference")


def extra_detail(seen: Sequence[int], planned: Sequence[int]) -> bool:
    """Much more fine detail than the original in a good part of the picture. Only more counts: a copy may lose detail."""
    return sum(a > b + 12 for a, b in zip(seen, planned)) > 0.08 * len(seen)


def frame_choice(frames: Sequence[int]) -> str:
    """An ffmpeg expression that is true for these frame numbers. Halved again and again: ffmpeg refuses a sum of more than 100
    terms in a row."""
    if len(frames) < 2:
        return f"eq(n,{frames[0]})" if frames else "0"
    half = len(frames) // 2
    return f"({frame_choice(frames[:half])}+{frame_choice(frames[half:])})"


class _Pictures:
    """The render's grid frames, and the planned picture of a segment made from its original."""

    def __init__(self, ctx: Context) -> None:
        t = ctx.plan.timeline
        self.ctx, self.w, self.h = ctx, t.width, t.height
        self.gw = GRID if t.width >= t.height else max(2, round(GRID * t.width / t.height))
        self.gh = GRID if t.height > t.width else max(2, round(GRID * t.height / t.width))
        self.size = self.gw * self.gh
        k = FINE / min(t.width, t.height)
        self.fw, self.fh = max(2, round(t.width * k)), max(2, round(t.height * k))
        self.texts = self._texts()
        self.text_frames = {(x["start"] + x["end"]) // 2 for x in self.texts}
        fine = sorted(self.text_frames | {(r.start + r.end) // 2 for r in ctx.map.pictures if r.top is None})
        small = f"scale={self.gw}:{self.gh}:flags=area,format=gray"
        graph = (f"[0:V:0]split=3[a][b][e];[a]{small}[c];[b]{_DETAIL},{small}[d];[c][d]vstack[o];"
                 f"[e]select='{frame_choice(fine)}',scale={self.fw}:{self.fh},format=gray[p]")
        raw, extra = self._decode(ctx.path, graph)
        both, full = 2 * self.size, self.fw * self.fh
        shots = [raw[i:i + both] for i in range(0, len(raw) - both + 1, both)]
        self.frames, self.details = [x[:self.size] for x in shots], [x[self.size:] for x in shots]
        self.fine = {f: extra[i * full:(i + 1) * full] for i, f in enumerate(fine) if (i + 1) * full <= len(extra)}
        self._planned: dict = {}

    def _decode(self, path: str, graph: str, **window: Any) -> tuple[bytes, bytes]:
        with tempfile.TemporaryDirectory(prefix="qc-") as folder:
            second = Path(folder) / "fine.raw"
            raw = self.ctx.raw(path, graph, "rawvideo", second=str(second), **window)
            return raw, second.read_bytes() if second.is_file() else b""

    def _texts(self) -> list[dict[str, Any]]:
        """Every planned caption and title: where it stands (centre, y from the bottom), its letter height, its id."""
        ctx, t = self.ctx, self.ctx.plan.timeline
        out = [{"start": a, "end": b, "kind": "segments", "id": s.segment_id, "text": s.title_text,
                "center": TITLE_CENTERS[s.title_position], "em": ctx.limits.title_size * min(t.width, t.height)}
               for a, b, s in ctx.map.titles]
        return out + [{"start": c.record_in, "end": c.record_in + c.duration_frames, "kind": "captions", "id": c.caption_id,
                       "text": c.text, "center": caption_center(t.width, t.height), "em": caption_em(ctx)}
                      for c in ctx.plan.captions]

    def planned(self, span: Span, frame: int) -> tuple[list[bytes], list[int], list[bytes], list[bytes], bytes] | None:
        """The original's frames around this moment, placed as planned: (small pictures, the cells the picture fills, fine
        detail per cell, full pictures, the full mask); the last two only for frames with text. None = not readable."""
        key = (span.segment.segment_id, frame)
        if key not in self._planned:
            self._planned[key] = self._place(span, frame)
        return self._planned[key]

    def fetch(self, wanted: Iterable[tuple[Span, int]]) -> None:
        """Fill the cache several at a time."""
        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(lambda x: self.planned(*x), wanted))

    def _place(self, span: Span, frame: int):
        gw, gh, fine = self.gw, self.gh, frame in self.text_frames
        src, tf = span.source, span.segment.transform
        zoom, pan, tilt = (tf.zoom_permille / 1000, tf.pan_px, tf.tilt_px) if tf else (1.0, 0, 0)
        cw, ch = self.fw, self.fh                          # working size; placement errors stay far below one cell
        k = cw / self.w
        put = f"overlay=x='(W-w)/2+{pan * k:.3f}':y='(H-h)/2-{tilt * k:.3f}'"
        # below the picture comes a white copy of it: the cells the picture covers
        graph = (f"[0:V:0]scale=iw*sar:ih,setsar=1,split=4[p][q][r][s];"
                 f"[r]scale={cw}:{ch},setsar=1,drawbox=t=fill:color=black[k1];[s]scale={cw}:{ch},setsar=1,"
                 "drawbox=t=fill:color=black[k2];"
                 f"[p]scale=w={cw * zoom:.2f}:h={ch * zoom:.2f}:force_original_aspect_ratio=decrease[pic];"
                 f"[q]scale=w={cw * zoom:.2f}:h={ch * zoom:.2f}:force_original_aspect_ratio=decrease,"
                 "drawbox=t=fill:color=white[area];"
                 f"[k1][pic]{put},split=3[a][e][g];[k2][area]{put},split[b][h];[a]scale={gw}:{gh}:flags=area,format=gray[c];"
                 f"[b]scale={gw}:{gh}:flags=area,format=gray[d];[e]{_DETAIL},scale={gw}:{gh}:flags=area,format=gray[f];"
                 "[c][d][f]vstack=inputs=3[o];[g]format=gray[g1];[h]format=gray[h1];"
                 + ("[g1][h1]vstack[p]" if fine else "[g1][h1]vstack,scale=2:2[p]"))
        rate = src.frame_rate.num / src.frame_rate.den
        start = None if src.is_still else max(0.0, float(span.source_time(frame, self.ctx.map.rate)) - 1.5 / rate)
        try:
            raw, extra = self._decode(src.path, graph, start_s=start, frames=1 if src.is_still else 3)
        except NotRun:
            return None
        size = gw * gh
        shots = [raw[i:i + 3 * size] for i in range(0, len(raw) - 3 * size + 1, 3 * size)]
        if not shots:
            return None
        return ([x[:size] for x in shots], [i for i, v in enumerate(shots[0][size:2 * size]) if v > 200],
                [x[2 * size:] for x in shots],
                [extra[i:i + cw * ch] for i in range(0, len(extra) - 2 * cw * ch + 1, 2 * cw * ch)] if fine else [],
                extra[cw * ch:2 * cw * ch] if fine else b"")

    def text_rows(self, frame: int, height: int | None = None) -> list[range]:
        """Rows (of `height`, else of the grid) that planned text may cover at this frame, with room for a renderer that
        draws it larger."""
        gh = height or self.gh
        ctx, t, out = self.ctx, self.ctx.plan.timeline, []
        for x in self.texts:
            if x["start"] <= frame < x["end"]:
                y = x["center"][1]
                half = text_lines(ctx, x["text"], x["em"])[0] * ctx.limits.text_line_height_em * x["em"] / t.height * 0.75
                out.append(range(max(0, math.floor((1 - y - half) * gh)), min(gh, math.ceil((1 - y + half) * gh))))
        return out

    def free(self, frame: int, cells: Iterable[int] | None = None) -> list[int]:
        rows = {r for rows in self.text_rows(frame) for r in rows}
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
    samples: list[tuple[int, list, list]] = []             # (region number, [(frame, planned, cells, difference)], dark)
    chosen: list[tuple[int, list[int], int, list]] = []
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
        frames = []
        for i in range(count):                             # a frame that is read for its text anyway serves as the sample
            part = usable[i * len(usable) // count:(i + 1) * len(usable) // count]
            frames.append(next((f for f in part if f in pics.text_frames), part[len(part) // 2]))
        # nearly black frames: a detector for wholly black ones misses them when something small is on top
        dark = _runs((f for f in usable if f not in black and _dark(pics, f)), join=6)
        frames += [(x + y) // 2 for x, y in dark[:20]]
        chosen.append((n, frames, count, dark))
    wanted = {(regions[n][2].segment.segment_id, f): (regions[n][2], f) for n, frames, _, _ in chosen for f in frames}
    for f in pics.text_frames:
        top = next((r.top for r in m.pictures if r.start <= f < r.end), None)
        if top is not None and f < last:
            wanted[(top.segment.segment_id, f)] = (top, f)
    pics.fetch(wanted.values())
    for n, frames, count, dark in chosen:
        top = regions[n][2]
        sid, found = top.segment.segment_id, []
        for f in frames:
            planned = pics.planned(top, f)
            cells = pics.free(f, planned[1]) if planned else []
            if len(cells) >= MIN_CELLS:
                d = pics.difference(f, planned[0], cells)
                if not d.clear and all(extra_detail([pics.details[f][i] for i in cells], [x[i] for i in cells])
                                       for x in planned[2]):
                    d = Difference(0.0, 255.0)
                found.append((f, planned[0], cells, d))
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
    """Where the plan has no footage the frame is black apart from planned text. Every frame is judged by its cells, and
    the middle one by its pixels too, because a thin line or small text hardly changes a cell."""
    inner = range(a + 1, b - 1) if b - a > 2 else range(a, b)
    lit = []
    for f in inner:
        cells = pics.free(f)
        if cells and sum(pics.frames[f][i] > 40 for i in cells) > 0.05 * len(cells):
            lit.append(f)
    f, spots = (a + b) // 2, 0
    if f in pics.fine and f not in lit:
        w, h, pixels = pics.fw, pics.fh, pics.fine[f]
        rows = {r for rows in pics.text_rows(f, h) for r in rows}
        dark_rows = [pixels[y * w:(y + 1) * w] for y in range(h) if y not in rows]
        spots = sum(v > 60 for row in dark_rows for v in row)
        if spots > 0.0005 * w * max(1, len(dark_rows)):
            lit = sorted([*lit, f])
    for x, y in _runs(lit, join=3):
        out.issues.append(ctx.issue("PICTURE_IN_GAP", cid, "a picture is shown where the plan has none", frames=(x, y),
                                    confidence=0.9))


def text_share(seen: Sequence[int], planned: Sequence[int], shift: float) -> float:
    """Share of pixels that differ strongly. Single pixels, not a mean: the letters and their outline may average to
    exactly the background's grey."""
    return sum(abs(a - b - shift) > 40 for a, b in zip(seen, planned)) / max(1, len(seen))


def _text_visible(ctx: Context, pics: _Pictures, out: Outcome, cid: str) -> None:
    """Planned text must change the picture where it stands, compared with the original without text."""
    m, t = ctx.map, ctx.plan.timeline
    items = [x for x in pics.texts if (x["start"] + x["end"]) // 2 < len(pics.frames)]
    w, h = pics.fw, pics.fh

    def judge(item: dict[str, Any]) -> float | None:
        """How much of the text box differs, beyond what differs beside it; None = cannot be measured."""
        f, text, (cx, cy), em = (item["start"] + item["end"]) // 2, item["text"], item["center"], item["em"]
        top = next(r.top for r in m.pictures if r.start <= f < r.end)
        if f not in pics.fine or any(x <= f < y for x, y in m.mixes):
            return None
        seen, full, mask = pics.fine[f], [bytes(w * h)], b""
        if top is not None:
            placed = pics.planned(top, f)
            if placed is None or not placed[3]:
                return None
            full, mask = placed[3], placed[4]
        lines, letters = text_lines(ctx, text, em)
        half_w = min(0.5, letters * ctx.limits.text_char_width_em * em / t.width / 2)
        half_h = lines * ctx.limits.text_line_height_em * em / t.height / 2
        columns = range(int((cx - half_w) * w), max(1, int((cx + half_w) * w)))
        box = range(max(0, int((1 - cy - half_h) * h)), min(h, math.ceil((1 - cy + half_h) * h)))
        taken = {r for rows in pics.text_rows(f, h) for r in rows}
        beside = [y for y in range(h) if y not in taken and min(abs(y - box.start), abs(y - box.stop)) < 3 * len(box)]
        # around a smaller picture a lower track's may show; only the pixels the picture fills are known then
        known = mask if sum(s.start <= f < s.end for s in m.video) > 1 else b""

        def cells(rows: Iterable[int]) -> list[int]:
            return [i for y in rows for i in range(y * w + columns.start, y * w + columns.stop)
                    if not known or known[i] > 200]
        inside, outside = cells(box), cells(beside)
        if len(inside) < 0.5 * len(box) * len(columns) or len(outside) < len(columns):
            return None
        best = None
        for p in full:
            diffs = sorted(seen[i] - p[i] for i in outside)
            shift = diffs[len(diffs) // 2]
            noise = text_share([seen[i] for i in outside], [p[i] for i in outside], shift)
            if best is None or noise < best[0]:
                best = (noise, text_share([seen[i] for i in inside], [p[i] for i in inside], shift))
        return None if best[0] > 0.1 else best[1] - 2 * best[0]
    shares = [judge(x) for x in items]
    for item, share in zip(items, shares):
        a, b, kind, name = item["start"], item["end"], item["kind"], item["id"]
        if share is None:
            out.for_person.append(f"Whether the text of {name} at {m.timecode(a)} is visible could not be measured.")
        elif share < 0.03:
            out.issues.append(ctx.issue("TEXT_NOT_VISIBLE", cid, "the picture is the original's where the text should be",
                                        frames=(a, b), confidence=0.8, **{kind: (name,)}))
    out.measured["text_shares"] = {i["id"]: None if x is None else round(x, 3) for i, x in zip(items, shares)}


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
    jobs = [(r.spans, a, b) for r in m.sounds if r.spans and (r.end - r.start) / rate >= MIN_REGION_S
            for a, b in _chunks(r, rate)]
    with ThreadPoolExecutor(WORKERS) as pool:
        levels = dict(zip([(a, b) for _, a, b in jobs], pool.map(lambda j: _planned_sound(ctx, *j), jobs)))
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
        for a, b in _chunks(r, rate):
            planned = levels[(a, b)]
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


def _chunks(region, rate: float) -> list[tuple[int, int]]:
    length = region.end - region.start
    parts = max(1, math.ceil(length / rate / CHUNK_S))
    return [(region.start + length * k // parts, region.start + length * (k + 1) // parts) for k in range(parts)]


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
