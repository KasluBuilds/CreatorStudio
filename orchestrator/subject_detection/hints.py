"""Tracks to rows for `short_form.derive_shorts(subject_hints=...)`: what has to stay in the picture, second by second."""
from __future__ import annotations

import statistics
from typing import Sequence

from .tracks import Track

WINDOW_S = 1.0
BODY = 2.4                      # shoulders are about this much wider than the face
BACKGROUND = 0.5                # a face smaller than this part of the largest one is somebody behind
SAME = 0.05                     # borders this near to each other are one framing
KNOWN = 1 / 3                   # below this part of the range the answer does not speak for the whole


def _window(tracks: Sequence[Track], a: float, b: float) -> tuple[float, float] | None:
    """Left and right border of everybody in front, or None."""
    people = []
    for k in tracks:
        here = [d for t, d in k.seen if a <= t < b]
        if here:
            people.append(tuple(statistics.median(getattr(d, v) for d in here) for v in ("x", "w", "h")))
    if not people:
        return None
    largest = max(h for _, _, h in people)
    front = [(x, w) for x, w, h in people if h >= BACKGROUND * largest]
    lo, hi = max(0.0, min(x - BODY * w / 2 for x, w in front)), min(1.0, max(x + BODY * w / 2 for x, w in front))
    return (lo, hi) if hi > lo else None        # a face that is almost out of the picture


def hints_from(tracks: Sequence[Track], start_s: float, end_s: float) -> list[dict]:
    """Rows marked `estimated`. Several people in front give one row that holds them all; if that is wider than an upright picture can show,
    `short_form` shows the whole picture instead of cutting somebody off. Who of them speaks is not known here.
    Seconds without a face have no row, except between two rows with the same place."""
    n = max(1, round((end_s - start_s) / WINDOW_S))
    edges = [start_s + (end_s - start_s) * i / n for i in range(n + 1)]
    found = [_window(tracks, a, b) for a, b in zip(edges, edges[1:])]
    if sum(f is not None for f in found) < KNOWN * n:
        return []
    rows: list[list] = []                   # [first second, last second, left, right]
    for i, f in enumerate(found):
        if f is None:
            continue
        last = rows[-1] if rows else None
        if last and abs(last[2] - f[0]) <= SAME and abs(last[3] - f[1]) <= SAME:
            last[1:] = [i, min(last[2], f[0]), max(last[3], f[1])]
        else:
            rows.append([i, i, *f])
    return [{"start_s": round(edges[i], 3), "end_s": round(edges[j + 1], 3), "x": round((lo + hi) / 2, 4), "width": round(hi - lo, 4), "estimated": True} for i, j, lo, hi in rows]
