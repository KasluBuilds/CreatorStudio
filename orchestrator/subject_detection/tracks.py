"""Faces of neighbouring pictures joined to tracks. A track is "person 1", "person 2" ... within one look at one recording; whoever leaves
the picture and comes back later gets a new number, and somebody else at the same place right after a cut keeps the old one: knowing better
would mean recognising them."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .detector import Detection, overlap

LOST_S = 1.5                    # a face may be turned away this long
STEP = 0.8                      # and move by this many of its own widths between two pictures
LEAST = 3                       # a face seen in fewer pictures is taken for a mistake


@dataclass
class Track:
    number: int
    seen: list[tuple[float, Detection]] = field(default_factory=list)       # (time in the recording, place)

    @property
    def start_s(self) -> float:
        return self.seen[0][0]

    @property
    def end_s(self) -> float:
        return self.seen[-1][0]

    def to_dict(self) -> dict:
        return {"person": self.number, "start_s": round(self.start_s, 3), "end_s": round(self.end_s, 3), "seen": len(self.seen),
                "places": [[round(t, 3), *(round(v, 3) for v in (d.x, d.y, d.w, d.h))] for t, d in self.seen]}


def _fit(before: Detection, now: Detection, steps: float) -> float:
    """How well `now` continues `before`; 0 = not the same face."""
    size = now.w / before.w
    if not 0.5 < size < 2:
        return 0.0
    away = max(abs(now.x - before.x) / before.w, abs(now.y - before.y) / before.h)
    return overlap(before, now) + max(0.0, 1 - away / (STEP * min(steps, 3))) if away <= STEP * min(steps, 3) else 0.0


def follow(pictures: Sequence[tuple[float, Sequence[Detection]]], every_s: float) -> list[Track]:
    """`pictures`: (time, faces) in order of time, `every_s` apart."""
    open_, done = [], []
    for t, faces in pictures:
        for k in [k for k in open_ if t - k.end_s > LOST_S]:
            open_.remove(k)
            done.append(k)
        pairs = sorted(((f, i, n) for i, k in enumerate(open_) for n, d in enumerate(faces) if (f := _fit(k.seen[-1][1], d, (t - k.end_s) / every_s)) > 0), reverse=True)
        used, taken = set(), set()
        for _, i, n in pairs:
            if i not in used and n not in taken:
                used.add(i)
                taken.add(n)
                open_[i].seen.append((t, faces[n]))
        open_ += [Track(0, [(t, d)]) for n, d in enumerate(faces) if n not in taken]
    out = sorted((k for k in done + open_ if len(k.seen) >= LEAST), key=lambda k: (k.start_s, k.seen[0][1].x))
    for n, k in enumerate(out, 1):
        k.number = n
    return out
