"""render_plan: validated edit plan -> one probed, atomically published MP4.

Steps: validate, check the target, check the sources, render the picture in H.264 pieces, extract every sound clip as
raw samples and place it at its exact sample, join (picture copied, sound mixed), probe, rename. Nothing is written
outside a private temp directory until the join, which writes a partial file next to the target.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Iterable

from edit_plan import EditPlan, validate_plan
from edit_plan.frames import to_rate

from . import graph, layout, output, text
from .media import Runner, SourceMedia, Tools, file_sha256, probe_source
from .model import (PEAK_CEILING_DB, PROFILES, SAMPLE_RATE, LoudnessTarget, Problem, RenderError, RenderResult,
                    output_size)

MAX_INPUTS = 6                               # open decoders per ffmpeg process (memory)
MAX_CHUNK_S = 10                             # only intervals shorter than this are grouped
AUDIO_BATCH = 12
MAX_SCALED_PIXELS = 40_000_000               # a zoomed picture is scaled as a whole; this bounds a frame to ~160 MB
MAX_HOURS = 6                                # a longer plan is a mistake; its temporary sound alone would be > 8 GB a track
SAMPLE_BYTES = 8                             # stereo float
SHORT_AUDIO = SAMPLE_RATE // 10


def render_plan(plan: EditPlan, out_path, *, profile: str = "review", allowed_output_roots: Iterable,
                overwrite: bool = False, runner: Runner | None = None, loudness: LoudnessTarget | None = None,
                verify_sources: bool = True) -> RenderResult:
    """Render `plan` to `out_path` (.mp4). Never raises for bad input or a failed render: see `problems`.

    profile: "review" (longest side at most 960, fast) or "final" (timeline size).
    loudness: None leaves the level alone; LoudnessTarget() applies one constant gain measured in a first pass.
    verify_sources=False skips the content hashes; the result says so (SOURCES_NOT_CHECKED).
    runner(argv, timeout_s, cwd) -> (return code, stdout, stderr) replaces the process runner in tests.
    Ctrl+C removes all temporary files and is passed on.
    """
    job = _Job(plan, profile, bool(overwrite), loudness, verify_sources)
    try:
        return job.run(out_path, allowed_output_roots, runner)
    except RenderError as exc:
        job.problems.append(exc.problem)
    except Exception as exc:  # noqa: BLE001 - the contract is a coded problem, never a traceback
        text_ = job.tools.scrub(str(exc)) if job.tools else ""
        job.problems.append(Problem("RENDER_INTERNAL_ERROR", "error", f"{type(exc).__name__} while rendering", text_))
    return RenderResult(False, problems=tuple(job.problems), command_count=job.tools.count if job.tools else 0,
                        profile=str(profile), plan_hash=job.plan_hash)


class _Job:
    def __init__(self, plan, profile, overwrite, loudness, verify):
        self.plan, self.profile_name, self.overwrite = plan, profile, overwrite
        self.loudness, self.verify = loudness, verify
        self.problems: list[Problem] = []
        self.tools: Tools | None = None
        self.plan_hash: str | None = None

    def warn(self, code: str, message: str, detail: str = "") -> None:
        self.problems.append(Problem(code, "warning", message, detail))

    # ------------------------------------------------------------------
    def run(self, out_path, roots, runner) -> RenderResult:
        if self.profile_name not in PROFILES:
            raise RenderError("INVALID_ARGUMENT", f"profile must be one of {sorted(PROFILES)}")
        if not isinstance(self.plan, EditPlan):
            raise RenderError("INVALID_ARGUMENT", "plan must be an EditPlan")
        lufs = self.loudness.integrated_lufs if isinstance(self.loudness, LoudnessTarget) else None
        if self.loudness is not None and not (isinstance(lufs, (int, float)) and -40 <= lufs <= -5):
            raise RenderError("INVALID_ARGUMENT", "loudness must be a LoudnessTarget between -40 and -5 LUFS")
        if not isinstance(roots, (str, bytes)) and isinstance(roots, Iterable):
            roots = [str(r) for r in roots]
        report = validate_plan(self.plan, backend="local", export_allowlist=roots if isinstance(roots, list) else ())
        self.plan_hash = report.plan_hash
        if not report.ok:
            self.problems += [Problem(i.code, "error", f"{i.path}: {i.message}") for i in report.errors]
            raise RenderError("PLAN_INVALID", f"the plan has {len(report.errors)} validation error(s)")
        target = output.check_target(out_path, roots, [s.path for s in self.plan.sources], self.overwrite)

        tl = self.plan.timeline
        self.total, self.rate = report.total_duration_frames, to_rate(tl.frame_rate).value
        if self.total > MAX_HOURS * 3600 * self.rate:
            raise RenderError("PLAN_TOO_LONG", f"the timeline is longer than {MAX_HOURS} hours")
        self.profile = PROFILES[self.profile_name]
        self.size = output_size(tl.width, tl.height, self.profile)
        self.intervals = layout.intervals(self.plan, self.total)
        self.clips = layout.audio_clips(self.plan)
        self.tools = Tools(runner)
        self.tools.private[str(target.parent)] = "<output>"
        work = Path(tempfile.mkdtemp(prefix="local-render-"))
        partial = output.partial_path(target)
        self.tools.private[str(work)] = "<work>"
        try:
            stamps = self.check_sources(work)
            pieces = self.picture(work)
            tracks = self.sound(work)
            loud = self.join(work, pieces, tracks, partial)
            self.check_output(partial)
            self.same_sources(stamps)
            digest = file_sha256(partial)
            output.publish(partial, target, self.overwrite)
        finally:                             # also on Ctrl+C: the running ffmpeg has been killed and reaped by then
            self.clean(work, partial)
        return RenderResult(True, str(target), self.total, *self.size, float(self.total / self.rate), digest,
                            tuple(self.problems), self.tools.count, self.profile_name, self.plan_hash, self.verify, loud)

    def clean(self, work: Path, partial: Path) -> None:
        shutil.rmtree(work, ignore_errors=True)
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            self.warn("CLEANUP_INCOMPLETE", f"a partial file could not be removed: {partial.name}")
        if work.exists():
            self.warn("CLEANUP_INCOMPLETE", f"a temporary directory could not be removed: {work.name}")

    # ------------------------------------------------------------------
    def check_sources(self, work: Path) -> dict[Path, tuple]:
        """Hash and probe every source that is used; fills self.media. Returns size/time stamps for a final check."""
        last: dict[str, int] = {}
        zoomed = []
        for it in self.intervals:
            for pic in (p for x in it.layers for p in x.pictures):
                last[pic.source_id] = max(last.get(pic.source_id, 0), pic.source_frame(it.end - 1))
                zoomed.append(pic)
        heard = {c.source_id for c in self.clips}
        self.media: dict[str, SourceMedia] = {}
        stamps: dict[Path, tuple] = {}
        for n, s in enumerate(self.plan.sources):
            if s.source_id not in last and s.source_id not in heard:
                continue
            path = Path(s.path)
            self.tools.private[s.path] = f"<source {s.source_id}>"
            if not path.is_file():
                raise RenderError("SOURCE_MISSING", f"source {s.source_id!r} is not a readable file")
            stamps[path] = _stamp(path)
            if self.verify and file_sha256(path) != s.content_hash:
                raise RenderError("SOURCE_CHANGED", f"source {s.source_id!r} does not match the content hash in the plan")
            real = s.path
            if s.is_still:                   # a private copy with a plain name: ffmpeg reads '%' in image names as a pattern
                ext = path.suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,5}", path.suffix) else ""
                real = str(work / f"still_{n}{ext}")
                shutil.copyfile(path, real)
            m = probe_source(self.tools, s.source_id, real, rate=to_rate(s.frame_rate).value, still=s.is_still,
                             need_video=s.source_id in last, need_audio=s.source_id in heard,
                             last_frame=last.get(s.source_id, 0))
            if m.hdr and s.source_id in last:
                self.warn("SOURCE_HDR_NOT_TONEMAPPED", f"source {s.source_id!r} is HDR; its colours will look wrong")
            self.media[s.source_id] = m
        if not self.verify:
            self.warn("SOURCES_NOT_CHECKED", "content hashes were not compared with the plan (verify_sources=False)")
        for pic in zoomed:
            m = self.media[pic.source_id]
            if m.width < 1 or m.height < 1:
                raise RenderError("PROBE_UNREADABLE", f"source {pic.source_id!r}: the picture size could not be read")
            w, h = graph.scaled_size(pic, m, self.size)
            if w * h > MAX_SCALED_PIXELS or max(w, h) > 16384:
                raise RenderError("ZOOM_TOO_LARGE", f"segment {pic.segment_id!r}: the zoomed picture would be "
                                                    f"{w:.0f}x{h:.0f}, more than this renderer handles")
        return stamps

    def same_sources(self, stamps: dict[Path, tuple]) -> None:
        if any(not p.is_file() or _stamp(p) != s for p, s in stamps.items()):
            raise RenderError("SOURCE_CHANGED", "a source file changed while rendering")

    # ------------------------------------------------------------------
    def picture(self, work: Path) -> list[str]:
        tl = self.plan.timeline
        texts = layout.text_items(self.plan)
        _, tight = text.build_ass(texts, tl.width, tl.height)
        for t in tight:
            self.warn("TEXT_MAY_NOT_FIT", f"on-screen text is probably too long for the frame: {t[:60]!r}")
        pieces, seen = [], 0
        groups = layout.chunks(self.intervals, max_inputs=MAX_INPUTS, max_frames=math.ceil(MAX_CHUNK_S * self.rate))
        for n, items in enumerate(groups):
            g = graph.ChunkGraph(items, self.media, self.rate, (tl.width, tl.height), self.size)
            end = g.start + g.frames
            now = [t for t in texts if t.start < end and t.end > g.start]
            ass = None
            if now:
                ass = f"text_{n:05d}.ass"
                (work / ass).write_text(text.build_ass(now, tl.width, tl.height)[0], encoding="utf-8", newline="\n")
            name = f"piece_{n:05d}.mp4"
            (work / "graph.txt").write_text(g.finish(ass), encoding="ascii", newline="\n")   # no command line limit
            what = f"picture frames {g.start}-{end - 1}"
            out, err = self.tools.run("ffmpeg", [*graph.QUIET, *g.inputs, "-/filter_complex", "graph.txt", "-map", "[out]",
                                                 *graph.video_encoder(self.profile, self.rate), "-progress", "pipe:1",
                                                 name], what=what, timeout=self.timeout(g.frames), cwd=str(work))
            self.decode_errors(what, err)
            made = re.findall(r"^frame=\s*(\d+)", out, re.MULTILINE)
            if not made or int(made[-1]) != g.frames:
                raise RenderError("FRAME_COUNT_MISMATCH", f"{what}: {made[-1] if made else 'no'} frames were made, "
                                                          f"{g.frames} are needed; a source may be damaged")
            pieces.append(name)
            seen += g.frames
        if seen != self.total:
            raise RenderError("FRAME_COUNT_MISMATCH", f"the schedule covers {seen} of {self.total} frames")
        return pieces

    def decode_errors(self, what: str, err: str) -> None:
        """ffmpeg reports a damaged original only as text and still exits with 0: silence or broken pictures fill the hole."""
        if err.strip():
            self.warn("SOURCE_DECODE_ERRORS", f"{what}: ffmpeg reported errors while reading the originals; the sound may have "
                                              "holes or the picture may be broken there",
                      self.tools.scrub("\n".join(err.strip().splitlines()[-15:]))[-2000:])

    def timeout(self, frames: int) -> float:
        """Generous on purpose: it stops a hung process, it does not judge a slow one."""
        return 300 + 4 * frames * max(1.0, self.size[0] * self.size[1] / 1e6)

    @property
    def samples(self) -> int:
        return layout.sample_at(self.total, self.rate)

    def sound(self, work: Path) -> list[str]:
        """One raw file per audio track, silence included, with every clip at its exact sample."""
        tracks: dict[str, str] = {}
        for t in dict.fromkeys(c.track_id for c in self.clips):
            tracks[t] = f"track_{len(tracks)}.raw"
            with open(work / tracks[t], "wb") as f:
                f.truncate(self.samples * SAMPLE_BYTES)
        for i in range(0, len(self.clips), AUDIO_BATCH):
            batch = [(c, self.media[c.source_id], f"clip_{n}.raw") for n, c in enumerate(self.clips[i:i + AUDIO_BATCH])]
            longest = max(c.samples for c, _, _ in batch)
            _, err = self.tools.run("ffmpeg", graph.audio_extract(batch),
                                    what=f"sound of {batch[0][0].segment_id!r} and following",
                                    timeout=300 + 2 * longest / SAMPLE_RATE, cwd=str(work))
            self.decode_errors("sound of " + ", ".join(repr(c.segment_id) for c, _, _ in batch), err)
            for clip, _, name in batch:
                raw = work / name
                got = raw.stat().st_size // SAMPLE_BYTES if raw.exists() else 0
                if got > clip.samples:
                    raise RenderError("SAMPLE_COUNT_MISMATCH", f"segment {clip.segment_id!r} gave too many samples")
                if got < clip.samples - SHORT_AUDIO:
                    self.warn("AUDIO_ENDS_EARLY", f"segment {clip.segment_id!r}: the source's sound ends "
                                                  f"{(clip.samples - got) / SAMPLE_RATE:.2f} s early; the rest is silent")
                if got:
                    with open(raw, "rb") as src, open(work / tracks[clip.track_id], "r+b") as dst:
                        dst.seek(clip.first_sample * SAMPLE_BYTES)
                        shutil.copyfileobj(src, dst, 1 << 20)
                raw.unlink(missing_ok=True)
        return list(tracks.values())

    # ------------------------------------------------------------------
    def join(self, work: Path, pieces: list[str], tracks: list[str], partial: Path) -> dict | None:
        length = self.samples / SAMPLE_RATE
        gain, loud = 0.0, None
        if self.loudness is not None:
            source = self.measure(graph.raw_inputs(tracks), graph.mix(len(tracks), 0, self.samples, limit=False), work)
            if source is None:
                self.warn("LOUDNESS_NOT_APPLIED", "the sound is silent or too quiet to measure")
            else:
                gain = round(self.loudness.integrated_lufs - source, 2)
                loud = {"target_lufs": float(self.loudness.integrated_lufs), "measured_lufs": source, "gain_db": gain,
                        "peak_ceiling_db": PEAK_CEILING_DB}
        (work / "pieces.txt").write_text("ffconcat version 1.0\n" + "".join(f"file {p}\n" for p in pieces),
                                         encoding="ascii", newline="\n")
        self.tools.run("ffmpeg", [
            *graph.QUIET, "-f", "concat", "-i", "pieces.txt", *graph.raw_inputs(tracks), "-filter_complex",
            graph.mix(len(tracks), 1, self.samples, gain_db=gain) + "[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", self.profile.audio_bitrate, "-ar", str(SAMPLE_RATE), *graph.color_tags(),
            "-video_track_timescale", str(graph.timescale(self.rate)), "-map_metadata", "-1", "-movflags", "+faststart",
            str(partial)], what="join", timeout=300 + 2 * length, cwd=str(work))
        if loud is not None:
            result = self.measure(["-i", str(partial)], "[0:a]anull", work)
            loud["result_lufs"] = result if result is not None else float(-99)
            if result is None or abs(result - self.loudness.integrated_lufs) > 1:
                self.warn("LOUDNESS_TARGET_MISSED", f"the result is at {loud['result_lufs']} LUFS; peaks were limited to "
                                                    f"{PEAK_CEILING_DB} dBFS")
        return loud

    def measure(self, inputs: list[str], graph_: str, work: Path) -> float | None:
        """Integrated loudness in LUFS; None for (near) silence."""
        args = ["-hide_banner", "-nostdin", "-nostats", "-v", "info", *inputs, "-filter_complex",
                f"{graph_},loudnorm=print_format=json[m]", "-map", "[m]", "-f", "null", "-"]
        _, err = self.tools.run("ffmpeg", args, what="loudness measurement",
                                timeout=300 + 2 * self.samples / SAMPLE_RATE, cwd=str(work))
        found = re.findall(r'"input_i"\s*:\s*"([^"]+)"', err)
        if not found:
            raise RenderError("LOUDNESS_UNREADABLE", "ffmpeg printed no loudness measurement")
        value = float(found[-1])
        return value if math.isfinite(value) and value > -60 else None

    def check_output(self, partial: Path) -> None:
        """The finished file must be what the plan says before anyone can see it."""
        data = self.tools.probe(str(partial), ["-count_packets", "-show_entries",
                                "stream=codec_type,codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,"
                                "start_time,nb_read_packets,sample_rate,channels"], "finished file")
        streams = {s.get("codec_type"): s for s in data.get("streams") or []}
        v, a = streams.get("video") or {}, streams.get("audio") or {}
        want = {"frames": self.total, "size": self.size, "video": ("h264", "yuv420p"), "rate": self.rate,
                "constant rate": self.rate, "start": 0, "audio": ("aac", str(SAMPLE_RATE), 2)}
        got = {"frames": _int(v.get("nb_read_packets")), "size": (v.get("width"), v.get("height")),
               "video": (v.get("codec_name"), v.get("pix_fmt")), "rate": _rate(v.get("r_frame_rate")),
               "constant rate": _rate(v.get("avg_frame_rate")), "start": float(v.get("start_time") or 0),
               "audio": (a.get("codec_name"), a.get("sample_rate"), a.get("channels"))}
        wrong = [f"{k} is {got[k]}, expected {want[k]}" for k in want if got[k] != want[k]]
        if wrong:
            raise RenderError("OUTPUT_CHECK_FAILED", "the finished file is not as planned: " + "; ".join(wrong))


def _stamp(path: Path) -> tuple:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _int(value) -> int:
    return int(value) if str(value).isdigit() else -1


def _rate(value) -> Fraction | None:
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
