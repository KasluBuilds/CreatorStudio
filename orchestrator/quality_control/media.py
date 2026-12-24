"""ffprobe and ffmpeg measurements of one file. Files are only read; nothing is written.

One decode pass measures everything (decode errors, frame count, black, frozen and silent intervals, level over time,
loudness), because decoding a long video several times is the slow part. The same function measures a range of an
original, so a finding in the render can be compared with what the recording itself contains.

Every process gets an argument list, no shell, a timeout, and only the `file` and `pipe` protocols, so a render that is
really a playlist cannot make ffmpeg open a network address.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Callable

from resolve_executor.timebase import TimebaseError, parse_rate

from .thresholds import QCThresholds

Runner = Callable[..., Any]
Interval = tuple[float, float]            # seconds, half-open
SAFE_INPUT = ["-protocol_whitelist", "file,pipe"]
FLOOR_DB = -120.0
WINDOW_SAMPLES = 4800                     # level window; 0.1 s at 48 kHz


class ToolError(Exception):
    """`code`: "unavailable" (tool missing or unusable), "timeout", or "unreadable" (the tool refused the file)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def run_tool(name: str, args: list[str], *, runner: Runner | None, timeout: float, binary: bool = False) -> Any:
    exe = shutil.which(name) or (name if runner is not None else None)
    if exe is None:
        raise ToolError("unavailable", f"{name} was not found")
    try:
        text = {} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}
        return (runner or subprocess.run)([exe, *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout,
                                          check=False, shell=False, **text)
    except subprocess.TimeoutExpired:
        raise ToolError("timeout", f"{name} did not finish within {timeout:g} s") from None
    except OSError as exc:
        raise ToolError("unavailable", f"{name} could not be started ({type(exc).__name__})") from None


# ------------------------------------------------------------------ ffprobe
@dataclass(frozen=True)
class VideoFacts:
    codec: str
    pixel_format: str
    width: int
    height: int
    sample_aspect: str
    frame_rate: Fraction | None           # nominal (r_frame_rate)
    average_rate: Fraction | None
    start_s: float
    duration_s: float | None


@dataclass(frozen=True)
class AudioFacts:
    codec: str
    sample_rate: int
    channels: int
    start_s: float
    duration_s: float | None


@dataclass(frozen=True)
class MediaFacts:
    container: str
    brand: str
    video: VideoFacts | None
    audio: AudioFacts | None
    audio_streams: int


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _rate(v: Any) -> Fraction | None:
    try:
        return parse_rate(str(v)).value
    except TimebaseError:
        return None


def probe(path: str, *, runner: Runner | None = None, timeout: float = 60) -> MediaFacts:
    proc = run_tool("ffprobe", ["-v", "error", *SAFE_INPUT, "-print_format", "json", "-show_format", "-show_streams",
                                "-i", os.path.abspath(path)], runner=runner, timeout=timeout)
    if proc.returncode != 0:
        raise ToolError("unreadable", " ".join((proc.stderr or "ffprobe refused the file").split())[:300])
    try:
        doc = json.loads(proc.stdout or "")
        streams = [s for s in doc["streams"] if isinstance(s, dict)]
        fmt = doc["format"]
        tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
        container = str(fmt.get("format_name") or "")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ToolError("unreadable", "ffprobe printed no usable description of the file") from None
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    sound = [s for s in streams if s.get("codec_type") == "audio"]
    v = a = None
    if video is not None:
        v = VideoFacts(str(video.get("codec_name") or ""), str(video.get("pix_fmt") or ""),
                       int(_num(video.get("width")) or 0), int(_num(video.get("height")) or 0),
                       str(video.get("sample_aspect_ratio") or "1:1"), _rate(video.get("r_frame_rate")),
                       _rate(video.get("avg_frame_rate")), _num(video.get("start_time")) or 0.0,
                       _num(video.get("duration")))
    if sound:
        s = sound[0]
        a = AudioFacts(str(s.get("codec_name") or ""), int(_num(s.get("sample_rate")) or 0),
                       int(_num(s.get("channels")) or 0), _num(s.get("start_time")) or 0.0, _num(s.get("duration")))
    return MediaFacts(container, tags.get("major_brand", "").strip(), v, a, len(sound))


# ------------------------------------------------------------------- ffmpeg
@dataclass(frozen=True)
class Window:
    start_s: float
    peak_db: float
    rms_db: float
    channel_peaks: tuple[float, ...]


@dataclass(frozen=True)
class Signal:
    """What one decode measured. Times are seconds from the start of the measured range."""
    frames: int | None
    errors: tuple[str, ...]
    black: tuple[Interval, ...]
    frozen: tuple[Interval, ...]
    silent: tuple[Interval, ...]
    windows: tuple[Window, ...]
    integrated_lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbtp: float | None

    @property
    def peak_db(self) -> float:
        return max((w.peak_db for w in self.windows), default=FLOOR_DB)

    def active_level(self, above_db: float) -> float | None:
        """Mean power of the windows louder than `above_db`; None when nothing is."""
        power = [10 ** (w.rms_db / 10) for w in self.windows if w.rms_db > above_db]
        return 10 * math.log10(sum(power) / len(power)) if power else None


_ERROR_LINE = re.compile(r"\[(?:error|fatal|panic)\] (.*)")
_FRAME = re.compile(r"frame=\s*(\d+)")
_LEVEL = re.compile(r"^lavfi\.astats\.(\w+)\.(Peak_level|RMS_level)=(\S+)")
_NUMBER = r"(-?(?:\d+(?:\.\d+)?(?:e[-+]?\d+)?|inf|nan))"


def _pairs(log: str, start_key: str, end_key: str) -> tuple[Interval, ...]:
    """Start/end lines of a detector. An interval still open at the end of the file has no end line: it lasts to
    the end (infinity, clipped by the caller)."""
    out: list[Interval] = []
    opened: float | None = None
    for m in re.finditer(rf"\b({start_key}|{end_key}):\s*{_NUMBER}", log):
        value = float(m.group(2))
        if m.group(1) == start_key:
            opened = max(0.0, value)
        elif opened is not None:
            out.append((opened, value))
            opened = None
    if opened is not None:
        out.append((opened, math.inf))
    return tuple(out)


def _db(text: str) -> float:
    value = _num(text)
    return FLOOR_DB if value is None else max(FLOOR_DB, value)      # "-inf" and "nan" mean no signal


def parse_signal(stdout: str, stderr: str, returncode: int, *, video: bool) -> Signal:
    windows: list[Window] = []
    start, levels = None, {}

    def flush() -> None:
        if start is not None and "Overall.Peak_level" in levels:
            channels = sorted((int(k.split(".")[0]), v) for k, v in levels.items() if k[0].isdigit())
            windows.append(Window(start, levels["Overall.Peak_level"], levels.get("Overall.RMS_level", FLOOR_DB),
                                  tuple(v for _, v in channels)))
    for line in stdout.splitlines():
        if line.startswith("frame:"):
            flush()
            m = re.search(r"pts_time:(\S+)", line)
            start, levels = (_num(m.group(1)) if m else None), {}
        elif m := _LEVEL.match(line):
            levels[f"{m.group(1)}.{m.group(2)}"] = _db(m.group(3))
    flush()

    errors = list(dict.fromkeys(m.group(1).strip() for m in _ERROR_LINE.finditer(stderr)))
    if any("No such filter" in e or "Option not found" in e for e in errors):
        raise ToolError("unavailable", "this ffmpeg lacks a needed filter: " + errors[0][:200])
    if returncode != 0 and not errors:
        errors = [f"ffmpeg ended with code {returncode}"]
    frames = [int(x) for x in _FRAME.findall(stderr)]
    summary = stderr.rpartition("Integrated loudness:")[2] if "Integrated loudness:" in stderr else ""

    def value(pattern: str) -> float | None:
        m = re.search(pattern, summary)
        return _num(m.group(1)) if m else None
    return Signal(frames=frames[-1] if video and frames else None, errors=tuple(errors),
                  black=tuple((float(a), float(b)) for a, b in
                              re.findall(rf"black_start:{_NUMBER} black_end:{_NUMBER}", stderr)),
                  frozen=_pairs(stderr, "freeze_start", "freeze_end"),
                  silent=_pairs(stderr, "silence_start", "silence_end"), windows=tuple(windows),
                  integrated_lufs=value(r"\bI:\s+(-?[\d.]+) LUFS"),
                  loudness_range_lu=value(r"\bLRA:\s+(-?[\d.]+) LU"),
                  true_peak_dbtp=value(r"True peak:\s+Peak:\s+(-?[\d.]+) dBFS"))


def measure(path: str, limits: QCThresholds, *, video: bool, audio: bool, frame_s: float, start_s: float | None = None,
            length_s: float | None = None, freeze_min_s: float | None = None, silence_dbfs: float | None = None,
            silence_min_s: float | None = None, freeze_noise: float | None = None, small: bool = False, runner: Runner | None = None, timeout: float = 1800) -> Signal:
    """Decode `path` (or the given range of it) once and measure the chosen streams. `small` averages the picture down
    first, which removes sensor noise."""
    chains, outputs = [], []
    if video:
        black_s = max(0.5, limits.black_min_frames - 0.5) * frame_s        # half a frame less: times are rounded
        freeze_s = limits.freeze_min_s if freeze_min_s is None else freeze_min_s
        noise_v = limits.freeze_noise if freeze_noise is None else freeze_noise
        chains.append(f"[0:V:0]{'scale=64:36:flags=area,' if small else ''}setpts=PTS-STARTPTS,blackdetect=d={black_s:.6f}:pic_th={limits.black_picture_ratio}:"
                      f"pix_th={limits.black_pixel_level},freezedetect=n={noise_v}:d={freeze_s:.6f}[v]")
        outputs += ["-map", "[v]", "-fps_mode", "passthrough", "-f", "null", "-"]
    if audio:
        noise = limits.silence_dbfs if silence_dbfs is None else silence_dbfs
        silence_s = limits.silence_min_s if silence_min_s is None else silence_min_s
        chains.append(f"[0:a:0]asetpts=PTS-STARTPTS,silencedetect=n={noise:.2f}dB:d={silence_s:.6f},"
                      f"asetnsamples=n={WINDOW_SAMPLES}:p=0,astats=metadata=1:reset=1:measure_perchannel=Peak_level:"
                      "measure_overall=Peak_level+RMS_level,ametadata=print:file=-,"
                      "ebur128=peak=true:framelog=quiet[a]")
        outputs += ["-map", "[a]", "-f", "null", "-"]
    if not chains:
        raise ValueError("nothing to measure")
    window = [] if start_s is None else ["-ss", f"{max(0.0, start_s):.6f}"]
    window += [] if length_s is None else ["-t", f"{length_s:.6f}"]
    proc = run_tool("ffmpeg", ["-hide_banner", "-nostdin", "-nostats", "-loglevel", "level+info", *SAFE_INPUT, *window,
                               "-i", os.path.abspath(path), "-filter_complex", ";".join(chains), *outputs],
                    runner=runner, timeout=timeout)
    return parse_signal(proc.stdout or "", proc.stderr or "", proc.returncode, video=video)


LONG_GRAPH = 8000


def decode_raw(path: str, graph: str, kind: str, *, start_s: float | None = None, length_s: float | None = None,
               frames: int | None = None, second: str | None = None, runner: Runner | None = None,
               timeout: float = 1800) -> bytes:
    """The output `[o]` of a filter graph as raw bytes ("rawvideo" or "s16le"). A graph with a second output `[p]` writes
    that one to the (temporary) file `second`, so one decode serves both."""
    window = [] if start_s is None else ["-ss", f"{max(0.0, start_s):.6f}"]
    window += [] if length_s is None else ["-t", f"{length_s:.6f}"]
    count = [] if frames is None else ["-frames:v", str(frames)]
    # a few frames are read with few threads: starting many decoder threads costs more than they save
    window = window if frames is None else ["-threads", "2", *window]
    pace = ["-fps_mode", "passthrough"] if kind == "rawvideo" else []
    if len(graph) > LONG_GRAPH:                  # Windows refuses command lines over 32,767 characters
        fd, script = tempfile.mkstemp(prefix="qc-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(graph)
            return _decode_raw(path, ["-/filter_complex", script], kind, window, pace, count, second, runner, timeout)
        finally:
            os.unlink(script)
    return _decode_raw(path, ["-filter_complex", graph], kind, window, pace, count, second, runner, timeout)


def _decode_raw(path, graph, kind, window, pace, count, second, runner, timeout) -> bytes:
    proc = run_tool("ffmpeg", ["-hide_banner", "-nostdin", "-v", "error", *SAFE_INPUT, *window, "-i",
                               os.path.abspath(path), *graph, "-map", "[o]", *pace, *count, "-f", kind,
                               "-", *([] if second is None else ["-map", "[p]", *pace, *count, "-f", kind, "-y", second])],
                    runner=runner, timeout=timeout, binary=True)
    if not proc.stdout:
        message = proc.stderr.decode("utf-8", "replace") if isinstance(proc.stderr, bytes) else str(proc.stderr or "")
        raise ToolError("unreadable", "ffmpeg gave no data: " + " ".join(message.split())[:200])
    return proc.stdout
