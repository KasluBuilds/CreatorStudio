"""Pictures out of a recording, one after the other, through the detector. The recording is only read; no picture is kept."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable, Iterator

from .detector import SIDE, Detection, Unavailable
from .hints import hints_from
from .tracks import Track, follow

FPS = 4
Detector = Callable[[bytes, int, int], list[Detection]]


@dataclass
class Look:
    status: str                             # ok | failed
    reason: str = ""
    pictures: int = 0
    tracks: list[Track] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"status": self.status, "reason": self.reason, "pictures": self.pictures, "people": [k.to_dict() for k in self.tracks],
                "note": "numbers, not names: one person can have several numbers, one number can cover two people, and only visible faces are found"}


def fitted(width: int, height: int) -> tuple[int, int]:
    k = SIDE / max(width, height)
    return max(1, round(width * k)), max(1, round(height * k))


def _pictures(path: str, start_s: float, end_s: float, w: int, h: int, timeout_s: float) -> Iterator[bytes]:
    argv = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start_s:.3f}", "-t", f"{end_s - start_s:.3f}", "-i", os.path.abspath(path), "-map", "0:V:0",
            "-an", "-sn", "-vf", f"fps={FPS},scale={w}:{h}:flags=area,setsar=1,pad={SIDE}:{SIDE}:0:0,format=bgr24", "-f", "rawvideo", "-"]
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL)
        slow = threading.Timer(timeout_s + 5 * (end_s - start_s), p.kill)      # an ffmpeg that is stuck must not hold up the caller
        slow.start()
        try:
            while len(raw := p.stdout.read(SIDE * SIDE * 3)) == SIDE * SIDE * 3:
                yield raw
            if p.wait(timeout_s):
                err.seek(0)
                raise OSError(err.read(2000).decode("utf-8", "replace").replace(os.path.abspath(path), os.path.basename(path)).strip()[:200] or f"exit code {p.returncode}")
        finally:                                # also when the caller stops early
            slow.cancel()
            p.stdout.close()
            if p.poll() is None:
                p.kill()
                p.wait()


def look(path: str | os.PathLike, start_s: float, end_s: float, detector: Detector, *, width: int, height: int, timeout_s: float = 60) -> Look:
    """`width` and `height`: the picture as displayed. Never raises on an unreadable recording."""
    if not end_s > start_s >= 0 or width <= 0 or height <= 0:
        return Look("failed", "the range or the size of the picture is not usable")
    w, h = fitted(width, height)
    seen: list[tuple[float, list[Detection]]] = []
    try:
        for n, raw in enumerate(_pictures(str(path), start_s, end_s, w, h, timeout_s)):
            seen.append((start_s + n / FPS, detector(raw, w, h)))
    except (OSError, subprocess.SubprocessError) as exc:
        return Look("failed", f"the pictures could not be read: {exc}", len(seen))
    if not seen:
        return Look("failed", "there is no picture in this range")
    return Look("ok", "", len(seen), follow(seen, 1 / FPS))


def subject_hints(path: str | os.PathLike, start_s: float, end_s: float, *, width: int, height: int, detector: Detector) -> list[dict]:
    """Like `short_form.motion.subject_hints`, from faces. An empty list means: no answer, ask the estimate from movement."""
    seen = look(path, start_s, end_s, detector, width=width, height=height)
    return hints_from(seen.tracks, start_s, end_s) if seen.status == "ok" else []


__all__ = ["FPS", "Look", "Unavailable", "look", "subject_hints"]
