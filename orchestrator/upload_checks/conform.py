"""A copy with a constant frame rate, for recordings of phones and screen recorders. Only on request: it encodes the picture again.

The original is opened for reading only. The copy goes to another folder, never over an existing file, and gets its name only after
it was checked. Pictures are repeated or left out so that every moment stays where it was; the sound keeps its times.
"""
from __future__ import annotations

import os
import re
import shutil
import uuid
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from creator_state import media
from quality_control.media import SAFE_INPUT, ToolError, run_tool

from .incoming import HDR, tool_errors

RATES = tuple(Fraction(*x) for x in ((24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (50, 1), (60000, 1001), (60, 1)))
NEAR = 0.03                 # a phone's average lies this close to the rate it was set to
LENGTH_SLACK_S = 0.15
LONGER_S = 1.0              # the last picture may be shown a little longer; a copy that is shorter lost something
TO_SDR = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"


class ConformError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class Conformed:
    file: Path
    frame_rate: Fraction
    duration_s: float
    original_duration_s: float
    sdr: bool
    left_out: tuple[str, ...] = ()          # further sound streams this ffmpeg cannot read


def choose_rate(average: float | None) -> Fraction:
    """The usual rate nearest to the measured average; 30 when the average is far from all of them (screen recorders)."""
    if not average:
        return Fraction(30)
    best = min(RATES, key=lambda r: abs(float(r) - average))
    return best if abs(float(best) - average) / float(best) <= NEAR else Fraction(30)


def _info(path: Path, prober: media.Prober) -> dict:
    p = prober.probe(path)
    if p["status"] != "ok":
        raise ConformError("NOT_READABLE" if p["status"] == "failed" else "TOOL_MISSING", "ffprobe cannot describe the file" if p["status"] == "failed" else str(p["error"]))
    info = media.parse_ffprobe(p["data"], "video")
    if not info["video"] or not info["container"]["duration_seconds"]:
        raise ConformError("NO_PICTURE", "the file has no picture or no length")
    return info


def _begins(path: Path, prober: media.Prober) -> float:
    try:
        return max(0.0, float(prober.probe(path)["data"]["format"]["start_time"]))
    except (KeyError, TypeError, ValueError):
        return 0.0


def _sounds(streams: list[dict], runner) -> tuple[list[int], tuple[str, ...]]:
    """Which sound streams can be copied. The first one is always tried, because it is the one that counts; a further one in a format this ffmpeg
    cannot read (spatial sound of newer phones) must not prevent the copy."""
    if len(streams) < 2:
        return list(range(len(streams))), ()
    known = set(re.findall(r"^ D.A... (\S+)", run_tool("ffmpeg", ["-hide_banner", "-codecs"], runner=runner, timeout=60).stdout or "", re.M))
    good = [i for i, a in enumerate(streams) if i == 0 or a["codec"] in known]
    return good, tuple(f"sound {i + 1} ({a['codec'] or 'unknown format'})" for i, a in enumerate(streams) if i not in good)


def make_constant(source, out_dir, *, rate: Fraction | None = None, sdr: bool = False, runner=None, timeout: float = 6 * 3600) -> Conformed:
    source, out_dir = Path(source).resolve(), Path(out_dir).resolve()
    if not source.is_file():
        raise ConformError("NOT_READABLE", "the recording was not found")
    if out_dir.is_relative_to(source.parent) or source.is_relative_to(out_dir):
        raise ConformError("SAME_FOLDER", "choose a folder outside the one of the original, otherwise both would be used in the edit")
    target = out_dir / f"{source.stem}.constant.mp4"
    if target.exists():
        raise ConformError("EXISTS", f"{target.name} is already there")
    prober = media.Prober.detect()
    info, before = _info(source, prober), source.stat()
    v = info["video"][0]
    hdr = v["color_transfer"] in HDR
    if sdr and not hdr:
        raise ConformError("NOT_HDR", "the recording is not HDR; leave --sdr out")
    rate = rate or choose_rate(v["frame_rate"]["fps"])
    out_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(out_dir).free < 3 * before.st_size + 500_000_000:
        raise ConformError("LITTLE_SPACE", "the copy can become three times as large as the original; free some space")
    part = out_dir / f"{target.name}.{uuid.uuid4().hex[:8]}.part"        # ours alone; the ingestion leaves *.part out
    keep = [] if sdr or not hdr else ["-color_primaries", "bt2020", "-color_trc", v["color_transfer"], "-colorspace", "bt2020nc"]
    picture = [f"fps={rate.numerator}/{rate.denominator}:start_time=0", *([TO_SDR] if sdr else []), "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    fmt = "yuv420p10le" if hdr and not sdr else "yuv420p"
    try:
        sounds, left_out = _sounds(info["audio"], runner)
    except ToolError as exc:
        raise ConformError("TOOL_FAILED", str(exc)) from exc
    # first_pts/start_time=0: sound or picture that begins late keeps its place against the other
    args = ["-hide_banner", "-nostdin", "-loglevel", "level+error", "-n", *SAFE_INPUT, "-i", str(source), "-map", "0:v:0", *(x for i in sounds for x in ("-map", f"0:a:{i}")),
            "-vf", ",".join(picture), "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", fmt, *keep,
            "-af", "aresample=async=1:first_pts=0", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-f", "mp4", str(part)]
    try:
        try:
            p = run_tool("ffmpeg", args, runner=runner, timeout=timeout)
        except ToolError as exc:
            raise ConformError("TOOL_FAILED", str(exc)) from exc
        if p.returncode or not part.is_file():
            raise ConformError("TOOL_FAILED", " ".join((p.stderr or "ffmpeg failed").replace(str(source), source.name).replace(str(part), part.name).split())[:300])
        if errors := tool_errors(p.stderr, source):         # ffmpeg goes on after damage, and the copy would look sound
            raise ConformError("DAMAGED", f"{len(errors)} error(s) while reading the recording: {'; '.join(dict.fromkeys(errors))[:300]}. Copy it from the camera again")
        made = _info(part, prober)
        m, length, wanted = made["video"][0], made["container"]["duration_seconds"], info["container"]["duration_seconds"]
        wrong, slack = [], max(LENGTH_SLACK_S, 2 / float(rate))
        if m["frame_rate"]["kind"] != "constant" or Fraction(m["frame_rate"]["fps_rational"]) != rate:
            wrong.append("the frame rate is not constant")
        begins = _begins(source, prober) if length < wanted - slack else 0.0        # some formats count the time before the first picture
        if not wanted - begins - slack <= length <= wanted + max(slack, LONGER_S):
            wrong.append(f"it is {length:.2f} s long instead of {wanted:.2f} s")
        if len(made["audio"]) != len(sounds):
            wrong.append(f"{len(made['audio'])} sound stream(s) instead of {len(sounds)}")
        for what, new, old in (("picture", m, v), *(("sound", *x) for x in zip(made["audio"], [info["audio"][i] for i in sounds]))):
            if new["duration_seconds"] and old["duration_seconds"] and new["duration_seconds"] < old["duration_seconds"] - slack:
                wrong.append(f"the {what} ends after {new['duration_seconds']:.2f} s instead of {old['duration_seconds']:.2f} s")
        if abs(m["display_width"] - v["display_width"]) > 1 or abs(m["display_height"] - v["display_height"]) > 1:
            wrong.append("the picture has another size")
        after = source.stat()
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            wrong.append("the original changed meanwhile")
        if wrong:
            raise ConformError("COPY_WRONG", "; ".join(wrong))
        os.rename(part, target)                 # fails when the name was taken meanwhile (Windows)
    finally:
        part.unlink(missing_ok=True)
    return Conformed(target, rate, length, wanted, sdr, left_out)
