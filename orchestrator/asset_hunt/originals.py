"""Simple sounds and title bars made on this computer, for when no file with clear rights is found. Nothing is copied from anywhere:
a sound is computed from noise and sine waves, a title bar is drawn by asset_sources.graphics."""
from __future__ import annotations

import array
import math
import random
import wave
from pathlib import Path

RATE = 48000
SOUNDS = {"whoosh": ("whoosh", "swoosh", "swish", "slide", "transition"), "click": ("click", "tick", "button", "key"),
          "pop": ("pop", "bubble", "plop"), "hit": ("hit", "impact", "boom", "thud"), "riser": ("riser", "rise", "build", "tension")}


def sound_for(words: list[str]) -> str | None:
    have = {w for p in words for w in p.lower().split()}
    return next((name for name, says in SOUNDS.items() if have & set(says)), None)


def _whoosh(r):
    n, low, band = int(0.7 * RATE), 0.0, 0.0                              # noise through a band that sweeps up and down
    for i in range(n):
        p = i / n
        f = 2 * math.sin(math.pi * (250 + 3200 * math.sin(math.pi * p) ** 2) / RATE)
        low += f * band
        band += f * (r.uniform(-1, 1) - low - 0.6 * band)
        yield band * math.sin(math.pi * p) ** 2


def _click(r):
    for i in range(int(0.05 * RATE)):
        yield (0.6 * math.sin(2 * math.pi * 2400 * i / RATE) + 0.4 * r.uniform(-1, 1)) * math.exp(-i / (0.004 * RATE))


def _pop(r):
    phase = 0.0
    for i in range(int(0.12 * RATE)):
        phase += 2 * math.pi * (300 + 700 * i / (0.12 * RATE)) / RATE
        yield math.sin(phase) * math.exp(-i / (0.03 * RATE))


def _hit(r):
    phase = 0.0
    for i in range(int(0.9 * RATE)):
        t = i / RATE
        phase += 2 * math.pi * (45 + 90 * math.exp(-t * 18)) / RATE
        yield math.sin(phase) * math.exp(-t * 5) + 0.3 * r.uniform(-1, 1) * math.exp(-t * 60)


def _riser(r):
    n, phase = 2 * RATE, 0.0
    for i in range(n):
        p = i / n
        phase += 2 * math.pi * (110 * 8 ** p) / RATE
        yield (0.6 * math.sin(phase) + 0.25 * r.uniform(-1, 1)) * p * p * min(1.0, (n - i) / (0.02 * RATE))


def make_sound(name: str, path: Path) -> Path:
    """A mono 48 kHz WAV with its loudest point at -3 dBFS. The same name always gives the same file."""
    x = list({"whoosh": _whoosh, "click": _click, "pop": _pop, "hit": _hit, "riser": _riser}[name](random.Random(name)))
    fade = min(240, len(x) // 8)
    for i in range(fade):
        x[-1 - i] *= i / fade
    for i in range(48):                                                   # one millisecond, against a click at the start
        x[i] *= i / 48
    gain = 0.708 / max(map(abs, x))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(array.array("h", (round(v * gain * 32767) for v in x)).tobytes())
    return path
