"""What a media file really contains, read with ffprobe. Nothing is guessed: what cannot be read is refused."""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Optional

from .problems import AssetSourceError

PROBE_TIMEOUT_S = 180


@dataclass(frozen=True)
class Media:
    has_video: bool
    has_audio: bool
    width: Optional[int]
    height: Optional[int]
    rate: Optional[Fraction]          # moving pictures only
    frames: Optional[int]             # moving pictures only
    duration_s: Optional[Fraction]


def _fraction(v: Any) -> Optional[Fraction]:
    try:
        f = Fraction(str(v))
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def probe(path: Path | str, runner: Optional[Callable[..., Any]] = None) -> Media:
    """`-count_packets` reads the file once and gives the real number of pictures; containers often do not store it."""
    args = ["ffprobe", "-v", "error", "-count_packets", "-show_entries",
            "stream=codec_type,width,height,avg_frame_rate,r_frame_rate,nb_read_packets,duration:"
            "stream_disposition=attached_pic:format=duration", "-of", "json", str(path)]
    try:
        done = (runner or subprocess.run)(args, capture_output=True, timeout=PROBE_TIMEOUT_S, check=False)
    except FileNotFoundError:
        raise AssetSourceError("FFPROBE_UNAVAILABLE", "ffprobe is not installed or not on PATH") from None
    except (OSError, subprocess.SubprocessError) as e:
        raise AssetSourceError("PROBE_FAILED", type(e).__name__) from None
    try:
        data = json.loads(done.stdout)
        streams = [s for s in data["streams"] if isinstance(s, dict)]
    except (ValueError, KeyError, TypeError):
        streams = []
    if done.returncode != 0 or not streams:
        raise AssetSourceError("PROBE_FAILED", f"ffprobe could not read {Path(path).name}")
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    total = _fraction((data.get("format") or {}).get("duration"))
    if video is None:
        return Media(False, audio is not None, None, None, None, None, total or (_fraction(audio.get("duration")) if audio else None))
    average, nominal = _fraction(video.get("avg_frame_rate")), _fraction(video.get("r_frame_rate"))
    packets, length = _fraction(video.get("nb_read_packets")), _fraction(video.get("duration")) or total
    count = int(packets) if packets else None
    if count and nominal and length:                     # some codecs store hidden pictures: never promise too many
        count = min(count, math.ceil(length * nominal))
    steady = average and nominal and abs(average / nominal - 1) < Fraction(1, 200)
    return Media(True, audio is not None, video.get("width"), video.get("height"), nominal if steady else None, count, length)
