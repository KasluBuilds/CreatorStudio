"""External programs and source files: running, probing, hashing and scrubbing of error text."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

from .model import RenderError

# runner(argv, timeout_s, cwd) -> (return code, stdout, stderr); may raise subprocess.TimeoutExpired or OSError
Runner = Callable[[list, float, "str | None"], tuple]
PROBE_TIMEOUT_S = 300
RATE_TOLERANCE = Fraction(1, 2500)            # tells 29.97 from 30 (1/1001 apart)
# Formats that are really scripts naming other files. Only the hashed source itself may be read.
SCRIPT_FORMATS = {"hls", "concat", "dash", "imf", "sdp", "webm_dash_manifest"}
_ALPHA = re.compile(r"^(yuva|gbrap|rgba|bgra|argb|abgr|ya\d|pal8|ayuv|vuya)")
_ANY_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)[^\n'\"<>|*?]*")


def default_runner(argv: list, timeout: float, cwd: str | None = None) -> tuple:
    """subprocess.run kills and reaps the child on a timeout and on Ctrl+C, so its files can be removed afterwards."""
    cp = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, cwd=cwd, shell=False)
    return cp.returncode, cp.stdout.decode("utf-8", "replace"), cp.stderr.decode("utf-8", "replace")


class Tools:
    """Runs ffmpeg/ffprobe, counts the calls and turns every failure into a RenderError."""

    def __init__(self, runner: Runner | None):
        self._runner = runner or default_runner
        self.count = 0
        self.private: dict[str, str] = {}    # real path -> what error text shows instead
        self._paths = {}
        for name, env in (("ffmpeg", "CREATOR_FFMPEG"), ("ffprobe", "CREATOR_FFPROBE")):
            found = os.environ.get(env) or shutil.which(name) or (name if runner else None)
            if not found:
                raise RenderError("FFMPEG_MISSING", f"{name} was not found on PATH")
            self._paths[name] = found

    def scrub(self, text: str) -> str:
        for real, shown in sorted(self.private.items(), key=lambda x: -len(x[0])):
            for form in {real, real.replace("\\", "/"), real.replace("/", "\\")}:
                text = re.sub(re.escape(form), lambda _m, shown=shown: shown, text, flags=re.IGNORECASE)
        return _ANY_PATH.sub("<path>", text)

    def run(self, name: str, args: list, *, what: str, timeout: float, cwd: str | None = None) -> tuple[str, str]:
        self.count += 1
        try:
            code, out, err = self._runner([self._paths[name], *args], timeout, cwd)
        except subprocess.TimeoutExpired:
            raise RenderError("RENDER_TIMEOUT", f"{what}: {name} did not finish within {timeout:.0f} s") from None
        except OSError as exc:
            raise RenderError("FFMPEG_NOT_STARTED", f"{what}: {name} could not run ({type(exc).__name__})") from None
        if code != 0:
            tail = self.scrub("\n".join(err.strip().splitlines()[-15:]))[-2000:]
            raise RenderError("FFMPEG_FAILED", f"{what}: {name} exited with code {code}", tail)
        return out, err

    def probe(self, path: str, extra: list, what: str) -> dict:
        out, _ = self.run("ffprobe", ["-v", "error", "-protocol_whitelist", "file", *extra, "-of", "json", path],
                          what=what, timeout=PROBE_TIMEOUT_S)
        try:
            data = json.loads(out)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except ValueError:
            raise RenderError("PROBE_UNREADABLE", f"{what}: ffprobe returned no usable data") from None


@dataclass(frozen=True)
class SourceMedia:
    """What the file itself says. Stream starts are seconds after `container_start`, the file's lowest timestamp."""
    path: str
    container_start: Fraction = Fraction(0)
    video: int | None = None                 # stream indices
    audio: int | None = None
    video_start: Fraction = Fraction(0)
    audio_start: Fraction = Fraction(0)
    width: int = 0                           # as displayed (rotation and pixel aspect applied)
    height: int = 0
    alpha: bool = False
    matrix: str | None = None                # colour matrix to assume when the file names none
    hdr: bool = False
    seek_margin: int = 0
    channels: int = 2

    @property
    def zero(self) -> Fraction:
        """Container time of source frame 0: the picture's start when there is one."""
        return self.audio_start if self.video is None else self.video_start


def _frac(value, default: Fraction = Fraction(0)) -> Fraction:
    try:
        return Fraction(str(value).replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return default


def probe_source(tools: Tools, sid: str, path: str, *, rate: Fraction, still: bool, need_video: bool, need_audio: bool,
                 last_frame: int) -> SourceMedia:
    """Read the file's real properties and refuse when they contradict the plan. `last_frame`: highest frame used."""
    what = f"source {sid!r}"
    data = tools.probe(path, ["-show_entries",
                              "format=format_name,start_time:stream=index,codec_type,start_time,width,height,pix_fmt,"
                              "sample_aspect_ratio,avg_frame_rate,r_frame_rate,nb_frames,channels,color_space,"
                              "color_transfer:stream_disposition=attached_pic:stream_side_data=rotation"], what)
    fmt = data.get("format") or {}
    names = set(str(fmt.get("format_name", "")).split(","))
    if names & SCRIPT_FORMATS:
        raise RenderError("SOURCE_FORMAT_REFUSED", f"{what} is a playlist or script, not media")
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    for need, stream, kind in ((need_video, v, "video"), (need_audio, a, "audio")):
        if need and stream is None:
            raise RenderError("SOURCE_STREAM_MISSING", f"{what} has no {kind} stream, the plan uses one")
    base = _frac(fmt.get("start_time"))
    # Formats without an index are entered at the next keyframe AFTER the position asked for, so ask much earlier.
    media = dict(path=path, container_start=base,
                 seek_margin=0 if names & {"mov", "mp4", "matroska", "webm", "avi"} else 12)
    if a is not None:
        media.update(audio=a["index"], audio_start=_frac(a.get("start_time"), base) - base,
                     channels=int(a.get("channels") or 2))
    if v is not None:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        sar = _frac(v.get("sample_aspect_ratio"), Fraction(1)) or Fraction(1)
        w = max(1, round(w * sar))
        turn = next((x.get("rotation") for x in v.get("side_data_list") or [] if "rotation" in x), 0)
        if round(float(turn or 0)) % 180:
            w, h = h, w
        pix, space = str(v.get("pix_fmt") or ""), v.get("color_space")
        unknown = space in (None, "", "unknown", "reserved") and pix.startswith(("yuv", "nv", "p0", "uyvy", "yuyv"))
        media.update(video=v["index"], video_start=_frac(v.get("start_time"), base) - base, width=w, height=h,
                     alpha=bool(_ALPHA.match(pix)), matrix=("bt709" if h >= 720 else "smpte170m") if unknown else None,
                     hdr=v.get("color_transfer") in ("smpte2084", "arib-std-b67"))
    if need_video and not still:
        _check_frames(tools, what, path, v, rate, last_frame)
    return SourceMedia(**media)


def _check_frames(tools: Tools, what: str, path: str, v: dict, rate: Fraction, last_frame: int) -> None:
    real = _frac(v.get("avg_frame_rate")) or _frac(v.get("r_frame_rate"))
    if abs(real - rate) > rate * RATE_TOLERANCE:
        raise RenderError("SOURCE_RATE_MISMATCH", f"{what}: the file averages {float(real):.3f} fps, the plan says "
                                                  f"{float(rate):.3f}; a variable or wrong rate cannot be placed exactly")
    count = str(v.get("nb_frames") or "")
    if not count.isdigit():
        d = tools.probe(path, ["-count_packets", "-select_streams", str(v["index"]), "-show_entries",
                               "stream=nb_read_packets"], what)
        count = str((d.get("streams") or [{}])[0].get("nb_read_packets") or "")
    if not count.isdigit():
        raise RenderError("PROBE_UNREADABLE", f"{what}: the number of frames could not be read")
    if last_frame >= int(count):
        raise RenderError("SOURCE_TOO_SHORT", f"{what} has {count} frames, the plan needs frame {last_frame}")


def file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
