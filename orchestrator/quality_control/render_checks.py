"""Checks of the rendered file against the plan.

A detector only says "black", "frozen" or "silent". Whether that is a defect depends on the plan and on the original:
a planned gap, a still or a recorded pause looks the same as lost footage. So each interval is split along the plan,
and where the plan has footage or sound the same detector is run on that range of the original. If the original shows
the same thing, the render is faithful and the interval is listed as explained, not reported.
"""
from __future__ import annotations

import math
from typing import Callable, Iterable

from resolve_executor.probe import FFPROBE_CODEC

from .context import Context, NotApplicable, NotRun, Outcome
from .media import Interval
from .plan_map import Span

SILENT_LUFS = -69.0          # ebur128 prints -70 when nothing passes its gate


# --------------------------------------------------------------------- file
def file_present(ctx: Context) -> Outcome:
    if ctx.file_ok:
        return Outcome()
    return Outcome([ctx.issue("FILE_MISSING", "file_present",
                              "the renderer gave no file" if not ctx.path else "the file is missing or empty")])


def container_codec(ctx: Context) -> Outcome:
    if not ctx.file_ok:
        raise NotRun("there is no rendered file")
    try:
        f = ctx.facts
    except NotRun as exc:
        if exc.code != "unreadable":
            raise
        return Outcome([ctx.issue("FILE_UNREADABLE", "container_codec", f"ffprobe: {exc}")])
    out = Outcome(measured={"container": f.container, "brand": f.brand})
    cid = "container_codec"
    exports = ctx.plan.exports if ctx.profile == "final" else ()
    formats = {e.format for e in exports} or {"mp4", "mov"}
    codecs = {FFPROBE_CODEC[e.codec] for e in exports} or {"h264", "hevc"}
    actual = "none" if "mp4" not in f.container.split(",") else "mov" if f.brand == "qt" else "mp4"
    if actual not in formats:
        out.issues.append(ctx.issue("CONTAINER_WRONG", cid, f"container {f.container!r} with brand {f.brand!r}; "
                                                            f"planned: {', '.join(sorted(formats))}"))
    if f.video:
        out.measured.update(video_codec=f.video.codec, pixel_format=f.video.pixel_format)
        if f.video.codec not in codecs:
            out.issues.append(ctx.issue("VIDEO_CODEC_WRONG", cid, f"video codec {f.video.codec!r}; planned: "
                                                                  f"{', '.join(sorted(codecs))}"))
        if f.video.pixel_format not in ctx.limits.pixel_formats:
            out.issues.append(ctx.issue("PIXEL_FORMAT_UNSUPPORTED", cid, f"pixel format {f.video.pixel_format!r}"))
    if f.audio:
        out.measured.update(audio_codec=f.audio.codec, sample_rate=f.audio.sample_rate, channels=f.audio.channels)
        if f.audio.codec not in ctx.limits.audio_codecs:
            out.issues.append(ctx.issue("AUDIO_CODEC_UNEXPECTED", cid, f"audio codec {f.audio.codec!r}"))
    return out


def _video(ctx: Context):
    if ctx.facts.video is None:
        raise NotRun("the file has no video stream")
    return ctx.facts.video


def streams_present(ctx: Context) -> Outcome:
    f, m = ctx.facts, ctx.map
    out = Outcome(measured={"video": f.video is not None, "audio_streams": f.audio_streams})
    if m.has_picture and f.video is None:
        out.issues.append(ctx.issue("VIDEO_STREAM_MISSING", "streams_present", "the plan has a picture, the file has none"))
    if m.audio and f.audio is None:
        out.issues.append(ctx.issue("AUDIO_STREAM_MISSING", "streams_present", "the plan has sound, the file has none"))
    if not m.audio and f.audio is not None and ctx.signal.peak_db > ctx.limits.silence_dbfs:
        out.issues.append(ctx.issue("AUDIO_UNEXPECTED", "streams_present",
                                    f"the plan has no sound, the file peaks at {ctx.signal.peak_db:.1f} dBFS"))
    return out


def frame_size(ctx: Context) -> Outcome:
    v, t = _video(ctx), ctx.plan.timeline
    out = Outcome(measured={"width": v.width, "height": v.height, "sample_aspect": v.sample_aspect})
    seen = f"{v.width}x{v.height}, pixel aspect {v.sample_aspect}; the timeline is {t.width}x{t.height}"
    # An encoder needs even sizes, so a scaled copy may be off by up to two pixels, and ffmpeg then writes a pixel
    # aspect a little off 1:1. Clearly non-square pixels are wrong: many players and platforms ignore them.
    num, _, den = v.sample_aspect.partition(":")
    pixel = int(num) / int(den) if num.isdigit() and den.isdigit() and int(num) and int(den) else 1.0
    if v.height <= 0 or abs(v.width - v.height * t.width / t.height) > 2 or abs(pixel - 1) > 0.05:
        out.issues.append(ctx.issue("ASPECT_WRONG", "frame_size", seen))
    elif ctx.profile == "final" and (v.width, v.height) != (t.width, t.height):
        out.issues.append(ctx.issue("FRAME_SIZE_WRONG", "frame_size", seen))
    return out


def frame_rate(ctx: Context) -> Outcome:
    v, want = _video(ctx), ctx.map.rate
    out = Outcome(measured={"nominal": str(v.frame_rate), "average": str(v.average_rate), "planned": str(want)})
    if v.frame_rate != want:
        out.issues.append(ctx.issue("FRAME_RATE_WRONG", "frame_rate", f"{v.frame_rate} fps, planned {want} fps"))
    elif v.average_rate is None or abs(v.average_rate / want - 1) > 0.001:
        out.issues.append(ctx.issue("FRAME_RATE_VARIABLE", "frame_rate",
                                    f"nominal {v.frame_rate} fps, but {v.average_rate} fps on average"))
    return out


def frame_count(ctx: Context) -> Outcome:
    _video(ctx)
    got, want = ctx.signal.frames, ctx.map.total
    if got is None:
        raise NotRun("ffmpeg reported no frame count")
    out = Outcome(measured={"decoded_frames": got, "planned_frames": want})
    if got != want:
        out.issues.append(ctx.issue("FRAME_COUNT_WRONG", "frame_count",
                                    f"{got} frames decode, the plan has {want} ({got - want:+d})",
                                    frames=(min(got, want), max(got, want))))
    return out


def full_decode(ctx: Context) -> Outcome:
    errors = ctx.signal.errors
    if not errors:
        return Outcome()
    more = f" (and {len(errors) - 3} more)" if len(errors) > 3 else ""
    return Outcome([ctx.issue("DECODE_ERRORS", "full_decode", "; ".join(e[:160] for e in errors[:3]) + more)])


def av_length(ctx: Context) -> Outcome:
    f, m, lim = ctx.facts, ctx.map, ctx.limits
    if f.video is None or f.audio is None or not m.audio:
        raise NotApplicable("the file or the plan does not have both picture and sound")
    v, a = f.video.duration_s, f.audio.duration_s
    if v is None or a is None:
        raise NotRun("the container does not state the length of both streams")
    out = Outcome(measured={"video_s": v, "audio_s": a, "start_offset_s": round(a_off := f.audio.start_s
                                                                                - f.video.start_s, 4)})
    heard_until = float(max(s.end for s in m.audio) / m.rate)      # sound may end before the picture when planned so
    if a > v + lim.av_length_tolerance_s or a < min(v, heard_until) - lim.av_length_tolerance_s:
        out.issues.append(ctx.issue("AV_LENGTH_DIFFERENCE", "av_length",
                                    f"picture {v:.3f} s, sound {a:.3f} s, planned sound until {heard_until:.3f} s"))
    if abs(a_off) > lim.av_start_tolerance_s:
        out.issues.append(ctx.issue("AV_START_OFFSET", "av_length", f"sound starts {a_off:+.3f} s after the picture"))
    return out


# ---------------------------------------------------------------- intervals
def frames_of(ctx: Context, intervals: Iterable[Interval]) -> list[tuple[int, int]]:
    rate, total = float(ctx.map.rate), ctx.map.total
    out = []
    for a, b in intervals:
        start = min(total, round(a * rate))
        end = total if math.isinf(b) else min(total, round(b * rate))
        if end > start:
            out.append((start, end))
    return out


def _subtract(ranges: list[tuple[int, int]], holes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    for x, y in holes:
        ranges = [p for a, b in ranges for p in ((a, min(b, x)), (max(a, y), b)) if p[1] > p[0]]
    return ranges


def _covers(intervals: Iterable[Interval], need_s: float) -> bool:
    """The detector found the same thing in (nearly) the whole wanted length of the original."""
    return sum(min(b, 1e9) - a for a, b in intervals) >= need_s


def _split(ctx: Context, ranges, regions, min_frames: int, judge: Callable) -> tuple[list, list[dict]]:
    """Cut every detected range along the plan regions. `judge(region, a, b)` returns (reason, None) when the plan or
    the original explains it, else (None, (span, evidence, confidence)). Neighbouring findings of one segment merge.
    `min_frames` is applied to what stays unexplained as a whole, so a defect that lies across a cut is not lost."""
    found: list[list] = []
    explained: list[dict] = []
    edge = min(3, min_frames)                             # shorter leftovers at a border are rounding of the detector
    for a, b in ranges:
        if b - a < min_frames:
            continue
        for r in regions:
            x, y = max(a, r.start), min(b, r.end)
            if y - x < edge:
                continue
            reason, finding = judge(r, x, y)
            if finding is None:
                explained.append({"start": x, "end": y, "why": reason})
            elif found and found[-1][1] == x and found[-1][2].segment is finding[0].segment:
                found[-1][1] = y
            else:
                found.append([x, y, *finding])
    chains: list[list[list]] = []
    for f in found:
        if chains and chains[-1][-1][1] == f[0]:
            chains[-1].append(f)
        else:
            chains.append([f])
    return [f for c in chains if c[-1][1] - c[0][0] >= min_frames for f in c], explained


def _against_original(ctx: Context, span: Span, sig, intervals, x: int, y: int, what: str):
    if sig is None:
        return None, (span, f"{what}, the plan has footage here; the original could not be compared", 0.6)
    need = 0.9 * float((y - x) / ctx.map.rate) - 0.5 / float(ctx.map.rate)
    if _covers(intervals, need):
        return f"the original is the same there ({what})", None
    return None, (span, f"{what}, but the original is not at this place", 0.95)


def black_frames(ctx: Context) -> Outcome:
    _video(ctx)

    def judge(r, x, y):
        if r.top is None:
            return "the plan has no footage here", None
        if r.fades:
            return "planned dip to black", None
        sig = ctx.source_signal(r.top, x, y, "video")
        return _against_original(ctx, r.top, sig, sig.black if sig else (), x, y, "the picture is black")
    found, explained = _split(ctx, frames_of(ctx, ctx.signal.black), ctx.map.pictures, 1, judge)
    return Outcome([ctx.issue("BLACK_UNPLANNED", "black_frames", why, frames=(a, b), segments=(s.segment.segment_id,),
                              confidence=c) for a, b, s, why, c in found], {"explained": explained})


def frozen_picture(ctx: Context) -> Outcome:
    _video(ctx)
    least = max(1, math.ceil(ctx.limits.freeze_min_s * float(ctx.map.rate)))

    def judge(r, x, y):
        if r.top is None:
            return "the plan has no footage here", None
        if r.top.source.is_still:
            return "planned still image", None
        # A review copy loses noise and tiny movements, so the original must move clearly for the copy to be wrong: it is
        # averaged down and judged with a wider limit. Its own stop may be cut by the range: half the length is enough.
        sig = ctx.source_signal(r.top, x, y, "video", freeze_min_s=float((y - x) / ctx.map.rate) / 2, small=True,
                                freeze_noise=ctx.limits.freeze_original_noise)
        return _against_original(ctx, r.top, sig, sig.frozen if sig else (), x, y, "the picture does not move")
    ranges = _subtract(frames_of(ctx, ctx.signal.frozen), frames_of(ctx, ctx.signal.black))
    found, explained = _split(ctx, ranges, ctx.map.pictures, least, judge)
    return Outcome([ctx.issue("FROZEN_UNPLANNED", "frozen_picture", why, frames=(a, b),
                              segments=(s.segment.segment_id,), confidence=c) for a, b, s, why, c in found],
                   {"explained": explained})


# -------------------------------------------------------------------- sound
def _sound(ctx: Context):
    if not ctx.map.audio:
        raise NotApplicable("the plan has no sound")
    if ctx.facts.audio is None:
        raise NotRun("the file has no audio stream")
    return ctx.signal


def _words_at(ctx: Context, span: Span, x: int, y: int) -> bool | None:
    """Does the transcript have words in this part of the source? None = there is no transcript of it."""
    entries = (ctx.transcript or {}).get(span.source.source_id)
    if entries is None:
        return None
    src_rate = span.source.frame_rate.num / span.source.frame_rate.den
    a, b = (float(span.source_time(f, ctx.map.rate)) * src_rate for f in (x, y))
    return any(e["text"].strip() and e["start_frame"] < b and a < e["end_frame"] for e in entries)


def _outside(intervals: Iterable[Interval], length: float) -> list[Interval]:
    out, at = [], 0.0
    for a, b in intervals:
        if a > at:
            out.append((at, min(a, length)))
        at = max(at, b)
    return out + ([(at, length)] if at < length else [])


def silence(ctx: Context) -> Outcome:
    sig, lim = _sound(ctx), ctx.limits
    least = max(1, math.floor(lim.silence_min_s * float(ctx.map.rate)))

    def judge_one(span: Span, x: int, y: int):
        length = float((y - x) / ctx.map.rate)
        gain = span.segment.audio_gain_db or 0
        src = ctx.source_signal(span, x, y, "audio", silence_min_s=0.05,
                                silence_dbfs=lim.silence_dbfs + lim.original_sound_margin_db - gain)
        speech = span.segment.purpose == "dialogue"
        what = f"no sound above {lim.silence_dbfs:g} dBFS for {length:.2f} s"
        if src is not None:
            # any real sound in the original is lost, however short it is compared with the pause around it
            heard = [(p, q) for p, q in _outside(src.silent, length) if q - p >= lim.original_sound_min_s]
            if not heard:
                return "the original is silent there too (a recorded pause)", None
            t = float(x / ctx.map.rate)
            return None, (span, f"{what}, but the original has sound there, from {t + heard[0][0]:.2f} s to "
                                f"{t + heard[-1][1]:.2f} s in the file", 0.95)
        words = _words_at(ctx, span, x, y) if speech else None
        if words is False:
            return "the transcript has no words there (a recorded pause)", None
        note = "the transcript has words there" if words else "the original could not be compared"
        return None, (span, f"{what}; {note}", 0.8 if words else 0.5)

    def judge(r, x, y):
        reasons = []
        for span in r.spans:                              # dialogue first, so lost speech is what gets reported
            reason, finding = judge_one(span, x, y)
            if finding is not None:
                return None, finding
            reasons.append(reason)
        return (reasons[0] if reasons else "the plan has no sound here"), None
    found, explained = _split(ctx, frames_of(ctx, sig.silent), ctx.map.sounds, least, judge)
    return Outcome([ctx.issue("SILENCE_IN_DIALOGUE" if s.segment.purpose == "dialogue" else "SILENCE_UNPLANNED",
                              "silence", why, frames=(a, b), segments=(s.segment.segment_id,), confidence=c)
                    for a, b, s, why, c in found], {"explained": explained})


def _db_sum(levels: Iterable[float]) -> float:
    total = sum(10 ** (v / 20) for v in levels)
    return 20 * math.log10(total) if total > 0 else -120.0


def audio_clipping(ctx: Context) -> Outcome:
    """Full-scale samples per level window, grouped by the segments that are heard there."""
    sig, lim, rate = _sound(ctx), ctx.limits, float(ctx.map.rate)
    out = Outcome(measured={"sample_peak_dbfs": round(sig.peak_db, 2), "true_peak_dbtp": sig.true_peak_dbtp})
    groups: dict[tuple[str, ...], list] = {}
    for w in sig.windows:
        if w.peak_db < lim.clip_dbfs:
            continue
        frame = min(ctx.map.total - 1, int(w.start_s * rate))
        spans = next((r.spans for r in ctx.map.sounds if r.start <= frame < r.end), ())
        groups.setdefault(tuple(s.segment.segment_id for s in spans), []).append((frame, w, spans))
    for ids, hits in groups.items():
        first, last, spans = hits[0][0], min(ctx.map.total, hits[-1][0] + max(1, round(0.1 * rate))), hits[0][2]
        peak = max(w.peak_db for _, w, _ in hits)
        sources = [ctx.source_signal(s, max(first, s.start), min(last, s.end), "audio") for s in spans]
        gains = [s.segment.audio_gain_db or 0 for s in spans]
        evidence = (f"{len(hits)} window(s) of about 0.1 s peak above {lim.clip_dbfs:g} dBFS, the highest at "
                    f"{peak:.2f} dBFS")
        if (len(spans) == 1 and gains[0] <= 0 and sources[0] is not None
                and sources[0].peak_db >= lim.clip_dbfs):
            out.issues.append(ctx.issue("AUDIO_CLIPPED_ORIGINAL", "audio_clipping", evidence + "; so does the original",
                                        frames=(first, last), segments=ids, confidence=0.8))
            continue
        # A mix cut off at full scale hides how far it was over, so the originals' peaks plus gain are used as well.
        over = peak
        if spans and all(s is not None for s in sources):
            over = max(peak, _db_sum(s.peak_db + g for s, g in zip(sources, gains)))
        down = max(1, math.ceil(over - lim.true_peak_max_dbtp))
        out.issues.append(ctx.issue("AUDIO_CLIPPING", "audio_clipping", evidence, frames=(first, last), segments=ids,
                                    confidence=0.9, data={"gain_down_db": down, "segments": list(ids)}))
    if not out.issues and sig.true_peak_dbtp is not None and sig.true_peak_dbtp > lim.true_peak_max_dbtp:
        out.issues.append(ctx.issue("TRUE_PEAK_HIGH", "audio_clipping", f"true peak {sig.true_peak_dbtp:.1f} dBTP, "
                                                                        f"limit {lim.true_peak_max_dbtp:g} dBTP"))
    return out


def channel_balance(ctx: Context) -> Outcome:
    sig = _sound(ctx)
    count = max((len(w.channel_peaks) for w in sig.windows), default=0)
    if count < 2:
        raise NotApplicable("the file has one audio channel or no measurable sound")
    peaks = [max(w.channel_peaks[c] for w in sig.windows if len(w.channel_peaks) > c) for c in range(count)]
    out = Outcome(measured={"channel_peaks_dbfs": [round(p, 1) for p in peaks]})
    dead = [c + 1 for c, p in enumerate(peaks) if p < ctx.limits.silence_dbfs]
    if dead and len(dead) < count:
        out.issues.append(ctx.issue("CHANNEL_SILENT", "channel_balance", f"channel(s) {dead} of {count} have no sound",
                                    confidence=0.9))
    return out


def loudness(ctx: Context) -> Outcome:
    sig, lim = _sound(ctx), ctx.limits
    lufs, lra = sig.integrated_lufs, sig.loudness_range_lu
    if lufs is None:
        raise NotRun("ffmpeg printed no loudness summary")
    if lufs <= SILENT_LUFS:
        raise NotApplicable("nothing in the file is loud or long enough for a loudness measurement")
    out = Outcome(measured={"integrated_lufs": lufs, "loudness_range_lu": lra})
    if not lim.loudness_min_lufs <= lufs <= lim.loudness_max_lufs:
        code = "LOUDNESS_LOW" if lufs < lim.loudness_min_lufs else "LOUDNESS_HIGH"
        out.issues.append(ctx.issue(code, "loudness", f"integrated loudness {lufs:.1f} LUFS, default range "
                                                      f"{lim.loudness_min_lufs:g} to {lim.loudness_max_lufs:g}"))
    if lra is not None and lra > lim.loudness_range_max_lu:
        out.issues.append(ctx.issue("LOUDNESS_RANGE_WIDE", "loudness", f"loudness range {lra:.1f} LU, default limit "
                                                                       f"{lim.loudness_range_max_lu:g}"))
    return out
