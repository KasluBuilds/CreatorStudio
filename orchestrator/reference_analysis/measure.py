"""What can be measured in a video file: cuts, zooms, pace, loudness, pauses, light and colour. The file is only read.

Every function returns numbers with a plain meaning; what they mean for an edit is said elsewhere (record.py) and marked as an
interpretation. Limits: a cut between two very similar pictures is missed; a soft
change between moving pictures too; what is said, music, captions and
graphics are not recognised.
"""
from __future__ import annotations

import json
import re
import shutil
import statistics as st
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from media_analysis.proxies import find_ffmpeg

W, H, FPS = 160, 90, 4
CUT, WEAK = 0.30, 0.08          # ffmpeg scene score: a cut; the least that is looked at for a change of frame size
MAX_S = 20 * 60                 # longer videos are refused: everything is held in memory (about 0.5 GB at this length)
MAX_PIXELS = 8192 * 4608
TIMEOUT_S = 300                 # for one run of ffmpeg over the file
STEP_S = 0.05                   # length of one sound window


class MeasureError(RuntimeError):
    pass


def _np():
    try:
        import numpy
    except ImportError:
        raise MeasureError("numpy is not installed: pictures and sound cannot be measured") from None
    return numpy


def _run(args: list[str]) -> subprocess.CompletedProcess:
    """ffmpeg over an untrusted file: what a file says about its length is not believed, so time, output and picture size are
    limited here (`-t` before the output counts what is written, also when pictures are repeated to fill a gap)."""
    exe = find_ffmpeg()
    if not exe:
        raise MeasureError("ffmpeg is not available: nothing is measured")
    args = [x for i, a in enumerate(args) for x in (("-max_pixels", str(MAX_PIXELS), a) if a == "-i" else (a,))]
    try:
        p = subprocess.run([exe, "-hide_banner", "-nostdin", *args[:-1], "-t", str(MAX_S), args[-1]], capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise MeasureError(f"ffmpeg needed more than {TIMEOUT_S} s: the file is not measured") from None
    if p.returncode:
        raise MeasureError("ffmpeg: " + p.stderr.decode("utf-8", "replace").strip()[-300:])
    return p


def probe(path: Path) -> dict:
    exe = shutil.which("ffprobe")
    if not exe:
        raise MeasureError("ffprobe is not available")
    try:
        p = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate", "-of", "json", str(path)], capture_output=True, timeout=60)
        d = json.loads(p.stdout)
        v = next(s for s in d["streams"] if s["codec_type"] == "video")
        a, b = (int(x) for x in v["avg_frame_rate"].split("/"))
        length = float(d["format"]["duration"])
        if not 0 < length <= MAX_S:
            raise MeasureError(f"only videos of up to {MAX_S // 60} minutes are measured")
        return {"duration_s": round(length, 3), "width": v["width"], "height": v["height"], "fps": round(a / b, 3) if b else None,
                "sound": any(s["codec_type"] == "audio" for s in d["streams"])}
    except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, subprocess.TimeoutExpired):
        raise MeasureError("not a video file that can be read") from None


def scene_changes(path: Path) -> list[tuple[float, float]]:
    out = _run(["-i", str(path), "-an", "-vf", f"scale=320:180,select='gt(scene,{WEAK})',metadata=print:file=-", "-f", "null", "-"]).stdout.decode()
    return [(float(t), float(s)) for t, s in re.findall(r"pts_time:([\d.]+).*?scene_score=([\d.]+)", out, re.S)]


def frames(path: Path):
    """Small pictures, FPS per second, as one array (n, H, W, 3)."""
    np = _np()
    raw = _run(["-i", str(path), "-an", "-vf", f"fps={FPS},scale={W}:{H}:flags=area,format=rgb24", "-f", "rawvideo", "-"]).stdout
    n = len(raw) // (W * H * 3)
    return np.frombuffer(raw[: n * W * H * 3], np.uint8).reshape(n, H, W, 3)


def scale_between(a, b, scales, shifts=(0.0,), step: int = 1) -> tuple[float, float, float]:
    """(scale, error, error without scaling): how much picture `a` has to be enlarged to become `b`. `shifts`: where
    the fixed point may lie; 0 is the middle, 0.5 an edge. `step`: compare only every so many points."""
    np = _np()
    best, plain = (1.0, float("inf")), None
    m = H // 10, W // 10                                                  # the edge is left out: enlarged pictures lack it
    rows, cols = np.arange(m[0], H - m[0], step), np.arange(m[1], W - m[1], step)
    target = b[rows][:, cols]
    for s in scales:
        for dy in shifts:
            for dx in shifts:
                room = abs(1 - 1 / s) / 2
                y = np.clip((rows - (H - 1) / 2) / s + (H - 1) / 2 + dy * 2 * room * H, 0, H - 1.001)
                x = np.clip((cols - (W - 1) / 2) / s + (W - 1) / 2 + dx * 2 * room * W, 0, W - 1.001)
                yi, xi = y.astype(int), x.astype(int)
                fy, fx = (y - yi)[:, None], (x - xi)[None, :]
                p = (a[yi][:, xi] * (1 - fy) * (1 - fx) + a[yi + 1][:, xi] * fy * (1 - fx) + a[yi][:, xi + 1] * (1 - fy) * fx + a[yi + 1][:, xi + 1] * fy * fx)
                e = float(np.abs(p - target).mean())
                if s == 1.0:
                    plain = e if plain is None else min(plain, e)
                if e < best[1]:
                    best = (s, e)
    return best[0], best[1], plain


def soft_changes(grey, cuts: list[float]) -> list[float]:
    """Times where one calm picture turns into another one without a cut: a dissolve, a fade or a slide."""
    np = _np()
    z = grey[:, ::2, ::2].reshape(len(grey), -1)
    z = z - z.mean(1, keepdims=True)
    z /= np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-3)
    like = lambda i, j: float(z[i] @ z[j])                                # noqa: E731  1 = the same picture
    out, i, half = [], FPS, FPS // 2
    while i + 3 * FPS < len(grey):
        j = i + FPS + half                                                # 1.5 s later
        if like(i, j) < 0.35 and like(i - FPS, i) > 0.8 and like(j, j + FPS) > 0.8 and not any((i - 1) / FPS <= c <= (j + 1) / FPS for c in cuts):
            out.append(round((i + j) / 2 / FPS, 2))
            i = j
        i += 1
    return out


def cuts_and_moves(changes, grey, duration: float) -> dict:
    """Cuts, changes of frame size inside the same picture (punch-in / punch-out) and slow zooms."""
    np, n = _np(), len(grey)
    steps = [round(1.08 + 0.07 * i, 2) for i in range(8)]                 # 1.08 to 1.57
    scales = [1.0, *steps, *(round(1 / s, 3) for s in steps)]
    cuts, last = [], -1.0
    for t, score in changes:
        i, j = max(0, int((t - 0.02) * FPS)), min(n - 1, int(t * FPS) + 1)
        if t - last < 0.2 or i >= n or j <= i:
            continue
        s, e, plain = scale_between(grey[i], grey[j], scales, (-0.35, 0.0, 0.35))
        same = s != 1.0 and plain > 4 and e < 0.55 * plain
        if same or score >= CUT:
            cuts.append({"at_s": round(t, 2), "kind": ("punch-in" if s > 1 else "punch-out") if same else "cut", "score": round(score, 2)})
            last = t
    for t in soft_changes(grey, [c["at_s"] for c in cuts]):
        cuts.append({"at_s": t, "kind": "soft", "score": None})
    cuts.sort(key=lambda c: c["at_s"])
    slow = [1.0, 1.01, 1.02, 1.03, 1.05, 1.08, 1.12]
    slow += [round(1 / s, 4) for s in slow[1:]]
    edges = [0.0, *(c["at_s"] for c in cuts), duration]
    moves, moving, looked = [], [], 0
    for a, b in zip(edges, edges[1:]):
        run = None
        for k in range(int(a * FPS) + 1, int(b * FPS) - 2 * FPS, FPS):    # pictures two seconds apart, inside one shot
            if k + 2 * FPS >= n:
                break
            x, y = grey[k], grey[k + 2 * FPS]
            looked += 1
            plain = float(np.abs(x - y)[H // 10:-(H // 10), W // 10:-(W // 10)].mean())
            s, e = 1.0, plain
            if 1.0 <= plain <= 30:                                        # still, or something else entirely: no zoom to look for
                s, e, plain = scale_between(x, y, slow, (-0.5, 0.0, 0.5), 2)
            moving.append(plain)
            way = 0 if s == 1.0 or plain < 1.0 or e > 0.6 * plain else (1 if s > 1 else -1)
            if way and run and run["way"] == way:
                run["end_s"] = k / FPS + 2
            else:
                if run:
                    moves.append(run)
                run = {"way": way, "start_s": k / FPS, "end_s": k / FPS + 2} if way else None
        if run:
            moves.append(run)
    zooms = [{"start_s": round(m["start_s"], 1), "end_s": round(m["end_s"], 1), "kind": "zoom in" if m["way"] > 0 else "zoom out"} for m in moves if m["end_s"] - m["start_s"] >= 3]
    return {"cuts": cuts, "zooms": zooms, "still_share": round(sum(m < 1.5 for m in moving) / looked, 3) if looked else None}


def pace(cuts: list[dict], duration: float) -> dict:
    at = [c["at_s"] for c in cuts]
    shots = sorted(b - a for a, b in zip([0.0, *at], [*at, duration]) if b > a)
    first = min(30.0, duration)
    longest = max(zip([0.0, *at], [*at, duration]), key=lambda p: p[1] - p[0])
    return {"cuts": len(cuts), "cuts_per_minute": round(len(cuts) / duration * 60, 2),
            "cuts_per_minute_first_30_s": round(sum(t < first for t in at) / first * 60, 2),
            "cuts_per_minute_by_quarter": [round(sum(duration * q / 4 <= t < duration * (q + 1) / 4 for t in at) / duration * 240, 2) for q in range(4)],
            "shot_median_s": round(st.median(shots), 2), "shot_p10_s": round(shots[int(len(shots) * 0.1)], 2), "shot_p90_s": round(shots[int(len(shots) * 0.9)], 2) if len(shots) > 1 else round(shots[0], 2),
            "longest_shot": {"start_s": round(longest[0], 1), "length_s": round(longest[1] - longest[0], 1)},
            "soft_changes": sum(c["kind"] == "soft" for c in cuts), "punch_in": sum(c["kind"] == "punch-in" for c in cuts), "punch_out": sum(c["kind"] == "punch-out" for c in cuts)}


def loudness(path: Path) -> dict:
    err = _run(["-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr.decode("utf-8", "replace")
    tail = err[err.rfind("Summary:"):]
    val = lambda name: float(m[1]) if (m := re.search(rf"{name}:\s+(-?[\d.]+)", tail)) else None  # noqa: E731
    return {"integrated_lufs": val("I"), "range_lu": val("LRA"), "true_peak_dbfs": val("Peak")}


def sound(path: Path, cuts: list[dict]) -> dict | None:
    np = _np()
    rate = 16000
    x = np.frombuffer(_run(["-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]).stdout, np.int16).astype(np.float32) / 32768
    w = int(rate * STEP_S)
    n = len(x) // w
    if n < 40:
        raise MeasureError("too little sound to measure")
    db = 20 * np.log10(np.maximum(np.sqrt((x[: n * w].reshape(n, w) ** 2).mean(1)), 1e-5))
    loud, floor = float(np.percentile(db, 90)), float(np.percentile(db, 5))
    if loud < -60:
        return None                                                       # a silent sound track
    quiet, gaps, start = db < loud - 25, [], None
    for i, q in enumerate([*quiet, False]):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * STEP_S >= 0.3:
                gaps.append((start * STEP_S, i * STEP_S))
            start = None
    before = np.array([db[max(0, i - 6):i].mean() if i else db[0] for i in range(n)])
    hits = [i * STEP_S for i in range(1, n) if db[i] - before[i] >= 8 and db[i] > loud - 12]
    near = lambda t: any(abs(h - t) <= 0.1 for h in hits)                 # noqa: E731
    covered = np.zeros(n, bool)
    for h in hits:
        k = int(h / STEP_S)
        covered[max(0, k - 2): k + 3] = True
    minutes = n * STEP_S / 60
    return {"loud_dbfs": round(loud, 1), "quietest_5_percent_below_loud_db": round(loud - floor, 1), "pauses_per_minute": round(len(gaps) / minutes, 2),
            "pause_median_s": round(st.median(b - a for a, b in gaps), 2) if gaps else None, "quiet_share": round(float(quiet.mean()), 3),
            "sudden_rises_per_minute": round(len(hits) / minutes, 2),
            "cuts_with_sudden_rise": round(sum(near(c["at_s"]) for c in cuts) / len(cuts), 3) if cuts else None, "expected_by_chance": round(float(covered.mean()), 3)}


def look(rgb) -> dict:
    np = _np()
    f = rgb[:: FPS * 2].astype(np.float32) / 255                          # one picture every two seconds
    luma = f @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    top, low = f.max(3), f.min(3)
    sat = np.where(top > 0.05, (top - low) / np.maximum(top, 0.05), 0)
    return {"brightness": round(float(luma.mean()), 3), "contrast": round(float(luma.std(axis=(1, 2)).mean()), 3), "saturation": round(float(sat.mean()), 3),
            "warmth": round(float((f[..., 0] - f[..., 2]).mean()), 3), "brightness_change_between_pictures": round(float(luma.mean(axis=(1, 2)).std()), 3)}


def measure(path: Path) -> dict:
    """Everything above for one file."""
    path = Path(path)
    np, info = _np(), probe(path)
    with ThreadPoolExecutor(3) as pool:                                   # three separate ffmpeg runs over the same file
        changes, pictures = pool.submit(scene_changes, path), pool.submit(frames, path)
        loud = pool.submit(loudness, path) if info["sound"] else None
        rgb = pictures.result()
        if len(rgb) < 2 * FPS:
            raise MeasureError("too short to measure")
        grey = (rgb.astype(np.uint16) @ np.array([54, 183, 19], np.uint16) >> 8).astype(np.float32)
        d = cuts_and_moves(changes.result(), grey, info["duration_s"])
        heard = sound(path, d["cuts"]) if info["sound"] else None
        return {"file": info, "pace": pace(d["cuts"], info["duration_s"]), "cut_list": d["cuts"], "zooms": d["zooms"], "still_share": d["still_share"],
                "look": look(rgb), "loudness": loud.result() if heard else None, "sound": heard}


def contact_sheet(path: Path, out: Path, *, every_s: float, start_s: float = 0.0, columns: int = 6, rows: int = 6) -> Path:
    """Pictures of the video on one page with their times, for a person or a model that looks at them. Stays on this computer."""
    out.parent.mkdir(parents=True, exist_ok=True)
    _run(["-y", "-ss", str(start_s), "-i", str(path), "-an", "-vf", f"fps=1/{every_s}:round=down,scale=320:-2,tile={columns}x{rows}:padding=4", "-frames:v", "1", "-update", "1", str(out)])
    return out
