"""Where in the picture something moves: an estimate of the subject's position for `subject_hints`.

In front of a fixed camera the person usually moves more than anything else. This module measures exactly that and no more: it
knows no faces and no people. Where nearly everything moves (a moving camera, a cut), where nothing does, or where two places
move alike, it gives no answer, and the framing stays "unchecked" as before.
"""
from __future__ import annotations

import os
import statistics
import subprocess
from typing import Callable, Sequence

COLUMNS, FPS, WINDOW_S = 64, 6, 1.0
CHANGED = 10                 # grey levels; below that it is noise of the camera or the compression
CAMERA = 0.45                # part of the picture that changes when the camera moves
LEAST = 0.0015               # part of the picture that has to move
REACH = 0.32                 # width around one subject: about what a vertical cut of a 16:9 picture shows
ONE_PLACE = 0.65             # part of the movement that has to lie within that width
EDGE = 10                    # grey levels between neighbours: an edge of something
SLIGHT = 3                   # grey levels an edge changes when the camera drifts slowly; camera noise is averaged out at this size
STIRRED = 0.35               # part of the edges elsewhere that move when the camera does
SAME = 0.07                  # positions this near to each other are one position


def _decode(path: str, start_s: float, length_s: float, rows: int, timeout_s: float) -> bytes:
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start_s:.3f}", "-t", f"{length_s:.3f}", "-i", os.path.abspath(path),
                           "-map", "0:V:0", "-an", "-sn", "-vf", f"fps={FPS},scale={COLUMNS}:{rows}:flags=area,format=gray", "-f", "rawvideo", "-"],
                          capture_output=True, timeout=timeout_s)
    return done.stdout if done.returncode == 0 else b""


def _columns(before: bytes, after: bytes, rows: int) -> list[int] | None:
    """Movement per column of the picture, or None when nearly all of it changed."""
    out, changed = [0] * COLUMNS, 0
    for i, (a, b) in enumerate(zip(before, after)):
        d = a - b if a > b else b - a
        if d > CHANGED:
            out[i % COLUMNS] += d
            changed += 1
    size = COLUMNS * rows
    return None if changed > CAMERA * size else out if changed >= LEAST * size else [0] * COLUMNS


def _camera_moves(frames: Sequence[bytes], rows: int, centre: float) -> bool:
    """True when edges away from the moving place move as well: a wall or a poster does not do that by itself."""
    first, stirred, edges = frames[0], 0, 0
    lo, hi = (centre - REACH / 2) * COLUMNS, (centre + REACH / 2) * COLUMNS
    for i in range(COLUMNS * (rows - 1)):
        x = i % COLUMNS
        if lo <= x <= hi or x == COLUMNS - 1:
            continue
        if abs(first[i] - first[i + 1]) > EDGE or abs(first[i] - first[i + COLUMNS]) > EDGE:
            edges += 1
            here = [f[i] for f in frames]
            stirred += max(here) - min(here) > SLIGHT
    return edges >= 5 and stirred > STIRRED * edges


def _place(columns: Sequence[int]) -> float | None:
    """The centre of the one place where the movement is, 0..1, or None."""
    total, n = sum(columns), max(1, round(REACH * COLUMNS))
    if not total:
        return None
    at = max(range(COLUMNS - n + 1), key=lambda i: sum(columns[i:i + n]))
    mass = sum(columns[at:at + n])
    if mass < ONE_PLACE * total:
        return None
    return sum((i + 0.5) * columns[i] for i in range(at, at + n)) / mass / COLUMNS


def subject_hints(path: str, start_s: float, end_s: float, *, width: int, height: int, decode: Callable = _decode, timeout_s: float = 300) -> list[dict]:
    """Rows for `derive_shorts(subject_hints={source_id: rows})`, marked `estimated`. `width` and `height`: the displayed size.
    Never raises on an unreadable file: no answer is an empty list."""
    if not end_s > start_s >= 0 or width <= 0 or height <= 0:
        return []
    rows = max(2, round(COLUMNS * height / width))
    try:
        raw = decode(path, start_s, end_s - start_s, rows, timeout_s)
    except (OSError, subprocess.SubprocessError):
        return []
    size = COLUMNS * rows
    frames = [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]
    per = round(WINDOW_S * FPS)
    found: list[float | None] = []
    for k in range(0, len(frames) - 1, per):
        part = frames[k:k + per + 1]
        moves = [m for a, b in zip(part, part[1:]) if (m := _columns(a, b, rows)) is not None]
        x = _place([sum(c) for c in zip(*moves)]) if len(moves) * 2 >= len(part) - 1 else None
        found.append(None if x is None or _camera_moves(part, rows, x) else x)
    # a single odd second (a wave, a bird) does not move the picture: the middle one of the places
    # measured around it counts (never a mean of two, where nobody is)
    calm = [None if x is None else statistics.median_low([y for y in found[max(0, i - 2):i + 3] if y is not None]) for i, x in enumerate(found)]
    parts: list[dict] = []
    for i, x in enumerate(calm):
        a, b = start_s + i * WINDOW_S, min(end_s, start_s + (i + 1) * WINDOW_S)
        if x is None:
            continue
        last = parts[-1] if parts else None
        if last and abs(last["xs"][0] - x) <= SAME:
            last["xs"].append(x)
            last["end_s"] = b                    # a second without movement in between: somebody who holds still is still there
        else:
            parts.append({"start_s": last["end_s"] if last else a, "end_s": b, "xs": [x]})
    if parts:
        parts[0]["start_s"], parts[-1]["end_s"] = start_s, end_s
    known = sum(x is not None for x in found)
    if known * 3 < len(found):                   # too little to speak for the whole range
        return []
    return [{"start_s": round(p["start_s"], 3), "end_s": round(p["end_s"], 3), "x": round(statistics.median_low(p["xs"]), 3), "estimated": True} for p in parts]
