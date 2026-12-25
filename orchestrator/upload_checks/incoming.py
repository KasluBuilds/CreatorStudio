"""Is this footage usable? Asked before it is catalogued, so that a damaged or unsuitable file is found now and not after an hour.

Nothing here changes, moves or deletes a file. The rules for names, kinds and ffprobe are those of the ingestion (`creator_state`).
"""
from __future__ import annotations

import os
import re
import shutil
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from creator_state import ingest, media, util
from quality_control.media import SAFE_INPUT, ToolError, run_tool

from .model import LOOK, REFUSED, UNKNOWN, FileReport, FolderReport, Problem

MIN_SECONDS = 1.0
LONG_SECONDS = 4 * 3600.0
LARGE_BYTES = 4 * 1024 ** 3         # above this the ingestion does not hash by itself (creator_state.media)
SMALL_SIDE = 480
SETTLE_S = 60.0                     # a file changed more recently may still be copying
QUIET_DB = -50.0                    # the loudest moment of a recording that holds speech lies well above this
MAX_PATH = 240                      # Windows programs without long-path support stop at 260, output names need room
SPACE_FACTOR = 2.0                  # analysis copies, review renders and exports together; a rough estimate
RATES = (8000, 11025, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000, 176400, 192000)
HDR = {"smpte2084": "HDR10", "arib-std-b67": "HLG"}
_ERROR = re.compile(r"(?:\[[^\]]+ @ [0-9a-fA-Fx]+\] )*\[(?:error|fatal)\] (.*)")      # as written by -loglevel level+...


def _name_problems(r: FileReport, path: str) -> None:
    base = os.path.basename(path)
    if len(path) > MAX_PATH:
        r.add("PATH_TOO_LONG", LOOK, f"the full path has {len(path)} letters", "use a shorter folder or file name")
    if any(ord(c) < 32 for c in base) or base != base.strip() or base.rstrip(".") != base:
        r.add("NAME_UNSAFE", REFUSED, "the name begins or ends with a space or dot, or holds a control character", "rename the file")
    elif base.startswith("-") or "%" in base:
        r.add("NAME_UNUSUAL", LOOK, "names with a leading '-' or a '%' confuse some video programs", "rename the file if a tool refuses it")


def _facts(info: dict) -> dict:
    v, a = (info["video"] or [None])[0], (info["audio"] or [None])[0]
    out = {"duration_s": info["container"]["duration_seconds"], "container": info["container"]["format_name"]}
    if v:
        out |= {"width": v["display_width"], "height": v["display_height"], "codec": v["codec"], "pixel_format": v["pix_fmt"],
                "frame_rate": v["frame_rate"]["fps"], "frame_rate_kind": v["frame_rate"]["kind"], "color_transfer": v["color_transfer"],
                "field_order": v["field_order"]}
    if a:
        out |= {"audio_codec": a["codec"], "sample_rate": a["sample_rate"], "channels": a["channels"], "audio_streams": len(info["audio"])}
    return out


def _stream_problems(r: FileReport, info: dict) -> None:
    v, a, f = info["video"], info["audio"], r.facts
    if r.kind == "video" and not v:
        r.add("NO_PICTURE", REFUSED if not a else LOOK, "the file has no picture", "use it as a sound file, or find the right recording")
    if r.kind in ("video", "audio") and not a:
        r.add("NO_SOUND", LOOK if v else REFUSED, "the file has no sound" + (": it can only be a cutaway, not the main recording" if v else ""))
    length = f["duration_s"]
    if r.kind in ("video", "audio"):
        if not length:
            r.add("NO_LENGTH", REFUSED, "the file does not say how long it is; it was probably not finished",
                  "copy it from the camera again, or repair it with the camera's own tool")
        elif length < MIN_SECONDS:
            r.add("TOO_SHORT", LOOK, f"only {length:.2f} s long")
        elif length > LONG_SECONDS:
            r.add("VERY_LONG", LOOK, f"{length / 3600:.1f} hours: every step takes long", "split it, or start with a part")
    if v:
        s = v[0]
        if not s["width"] or not s["height"]:
            r.add("NO_PICTURE_SIZE", REFUSED, "the size of the picture is unknown")
        elif min(s["width"], s["height"]) < SMALL_SIDE:
            r.add("SMALL_PICTURE", LOOK, f"{s['width']}x{s['height']} looks soft when enlarged")
        kind = s["frame_rate"]["kind"]
        if kind != "constant":
            r.add("FRAME_RATE_NOT_CONSTANT", REFUSED, "the frame rate changes or is unknown (usual for phones and screen recorders); cuts would drift",
                  "python -B -m upload_checks make-constant <file> --out <other folder>, then use the copy")
        if s["color_transfer"] in HDR:
            r.add("HDR_PICTURE", LOOK, f"{HDR[s['color_transfer']]} picture: colours look pale in an ordinary video",
                  "switch HDR off in the camera, or make a copy with make-constant --sdr")
        if s["field_order"] not in (None, "progressive", "unknown"):
            r.add("INTERLACED", LOOK, "interlaced picture: moving edges can show combs")
        if len(v) > 1:
            r.add("SEVERAL_PICTURES", LOOK, f"{len(v)} picture streams; only the first is used")
    if a:
        if a[0]["sample_rate"] not in RATES:
            r.add("SAMPLE_RATE_UNUSUAL", LOOK, f"sample rate {a[0]['sample_rate']} Hz")
        if len(a) > 1:
            r.add("SEVERAL_SOUNDS", LOOK, f"{len(a)} sound streams; only the first is used, so check that it holds your voice")
        sound, picture = a[0]["duration_seconds"], v[0]["duration_seconds"] if v else None
        if sound and picture and abs(sound - picture) > max(0.5, 0.01 * picture):
            r.add("SOUND_AND_PICTURE_DIFFER", LOOK, f"sound {sound:.1f} s, picture {picture:.1f} s")


def tool_errors(stderr: str | None, path) -> list[str]:
    """What ffmpeg called an error, without the folder of the file."""
    found = (_ERROR.match(x) for x in (stderr or "").splitlines())
    return [m[1].replace(str(path), os.path.basename(path)).strip()[:160] for m in found if m]


@dataclass(frozen=True)
class Played:
    """The whole file read as a player would. A header can be intact while the pictures behind it are not."""
    failed: str | None = None           # why it could not be done
    errors: tuple[str, ...] = ()
    peak_db: float | None = None


def play(path, *, runner=None, timeout: float = 3600) -> Played:
    # fps_mode vfr: the times of the recording are kept; otherwise rounding them to a fixed rate is reported as an error
    try:
        p = run_tool("ffmpeg", ["-hide_banner", "-nostdin", "-nostats", "-loglevel", "level+info", *SAFE_INPUT, "-i", str(path),
                                "-map", "0:v:0?", "-map", "0:a:0?", "-af", "volumedetect", "-fps_mode", "vfr", "-enc_time_base:v", "demux", "-f", "null", "-"],
                     runner=runner, timeout=timeout)
    except ToolError as exc:
        return Played(failed=str(exc))
    errors = tool_errors(p.stderr, path)
    if p.returncode and not errors:
        errors = [f"ffmpeg stopped with exit code {p.returncode}"]
    peak = re.search(r"max_volume: (-?[\d.]+) dB", p.stderr or "")
    return Played(errors=tuple(errors), peak_db=float(peak[1]) if peak else None)


def add_played(r: FileReport, played: Played, has_sound: bool, advice: str) -> None:
    if played.failed:
        r.add("NOT_DECODED", UNKNOWN, f"the file could not be played through: {played.failed}")
        return
    if played.errors:
        r.add("DAMAGED", REFUSED, f"{len(played.errors)} error(s) while playing it through: {'; '.join(dict.fromkeys(played.errors))[:400]}", advice)
    if has_sound:
        level = played.peak_db
        if level is None:
            if not played.errors:
                r.add("LEVEL_UNKNOWN", UNKNOWN, "the loudness of the sound could not be measured")
            return
        r.facts["peak_db"] = level
        if level < QUIET_DB:
            r.add("SOUND_SILENT", LOOK, f"the loudest moment is {level:.0f} dB: this is silence or nearly so", "check the microphone")
        elif level >= -0.1:
            r.add("SOUND_AT_LIMIT", LOOK, "the sound reaches the upper limit and may be distorted")


def check_file(path, name: str, kind: str, prober: media.Prober, *, decode: bool = True, runner=None, timeout: float = 3600,
               now: Callable[[], float] = time.time) -> FileReport:
    r, path = FileReport(name, kind), str(path)
    _name_problems(r, path)
    try:
        st = os.stat(path)
        media.open_probe_read(path)
    except OSError as exc:
        r.add("NOT_READABLE", REFUSED, f"the file cannot be opened ({type(exc).__name__})", "close the program that uses it, or check the drive")
        return r
    r.facts["bytes"] = st.st_size
    if st.st_size == 0:
        r.add("EMPTY", REFUSED, "the file has no content", "copy it again")
        return r
    if now() - st.st_mtime < SETTLE_S:
        r.add("JUST_CHANGED", LOOK, "the file changed within the last minute", "wait until copying has finished, then check again")
    if st.st_size > LARGE_BYTES:
        r.add("VERY_LARGE", LOOK, "larger than 4 GB: the ingestion takes no checksum by itself", "ingest it with --hash always")
    if kind not in ("video", "audio", "image"):
        return r
    probe = prober.probe(path)
    if probe["status"] == "unavailable":
        r.add("NOT_CHECKED", UNKNOWN, "ffprobe is missing, so the content was not looked at", "install FFmpeg")
        return r
    if probe["status"] != "ok" and "timed out" in probe["error"]:
        r.add("NOT_CHECKED", UNKNOWN, "ffprobe took too long to describe the file", "check the drive, then try again")
        return r
    if probe["status"] != "ok":
        r.add("DAMAGED", REFUSED, "not a readable media file: " + " ".join(probe["error"].replace(path, name).split())[:200],
              "copy it from the camera again; a recording that was cut off can sometimes be repaired by the camera itself")
        return r
    info = media.parse_ffprobe(probe["data"], kind)
    if kind == "image":
        r.facts |= {k: (info["image"] or {}).get(k) for k in ("width", "height", "codec")}
        if not info["image"]:
            r.add("DAMAGED", REFUSED, "no picture found in the file")
        return r
    r.facts |= _facts(info)
    _stream_problems(r, info)
    if decode:
        add_played(r, play(path, runner=runner, timeout=timeout), "sample_rate" in r.facts,
                   "copy it from the camera again; if the original is damaged too, use another take")
    if os.stat(path).st_size != st.st_size:
        r.add("STILL_CHANGING", REFUSED, "the file changed while it was checked", "wait until copying has finished, then check again")
    return r


def _duplicates(report: FolderReport, paths: dict[str, str]) -> None:
    """Same size first, then the same content: only files that can be equal are hashed."""
    by_size = defaultdict(list)
    for r in report.files:
        if r.facts.get("bytes"):
            by_size[r.facts["bytes"]].append(r)
    for group in by_size.values():
        seen: dict[str, str] = {}
        for r in group if len(group) > 1 else ():
            try:
                digest = util.sha256_file(Path(paths[r.name]))
            except OSError:
                r.add("NOT_COMPARED", UNKNOWN, "could not be read to look for a copy of it")
                continue
            if digest in seen:
                r.add("SAME_CONTENT", LOOK, f"identical to {seen[digest]}; only one of them is used")
            seen.setdefault(digest, r.name)


def check_folder(folder, *, decode: bool = True, prober: media.Prober | None = None, runner=None, work_dir=None,
                 now: Callable[[], float] = time.time) -> FolderReport:
    """Every file the ingestion would take, and what it would leave out. `work_dir`: where the project will be (for the free space)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"not a folder: {folder.name}")
    scan, prober = ingest.scan_folder(folder), prober or media.Prober.detect()
    report = FolderReport(decoded=decode)
    report.left_out = [{"name": x["rel"], "reason": x["reason"]} for x in scan.skipped + scan.ignored]
    for x in scan.errors:
        report.problems.append(Problem("NOT_READABLE", REFUSED, f"{os.path.basename(x['path'])}: {x['error'].split(':')[0]}"))
    paths = {e.rel: e.path for e in scan.files}
    report.files = [check_file(e.path, e.rel, e.media_class, prober, decode=decode, runner=runner, now=now) for e in scan.files]
    _duplicates(report, paths)
    films = [r for r in report.files if r.kind == "video"]
    if not films:
        report.problems.append(Problem("NO_VIDEO", REFUSED, "there is no video recording in this folder"))
    elif not any("sample_rate" in r.facts and "width" in r.facts and r.verdict != REFUSED for r in films):
        report.problems.append(Problem("NO_MAIN_RECORDING", REFUSED, "no video with picture and sound is usable as it is", "see the files below"))
    need = int(SPACE_FACTOR * sum(r.facts.get("bytes", 0) for r in report.files)) + 1_000_000_000
    free = shutil.disk_usage(work_dir or folder).free
    if free < need:
        report.problems.append(Problem("LITTLE_SPACE", LOOK, f"{free / 1e9:.1f} GB are free, about {need / 1e9:.1f} GB are useful for this footage",
                                       "free some space before rendering"))
    return report
