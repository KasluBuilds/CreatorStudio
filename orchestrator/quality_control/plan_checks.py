"""Checks of the plan itself, its transcript, its rights statements and its originals. They need no rendered file."""
from __future__ import annotations

import hashlib
import math
import os
from dataclasses import replace
from itertools import combinations

from edit_plan.capability import TITLE_CENTERS, caption_center, caption_size
from edit_plan.frames import half_open, to_rate

from .context import Context, NotApplicable, NotRun, Outcome
from .plan_map import Span

# validate_plan codes that another check here reports in its own words
_ELSEWHERE = {"CAPTION_NOT_QUOTED", "ASSET_RIGHTS_NOT_CLEARED"}
# the caller's export allowlist is not known here, and the file already exists
_NOT_OURS = {"EXPORT_NOT_ALLOWLISTED"}


def _index(path: str) -> int | None:
    parts = path.split("/")
    return int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None


def plan_valid(ctx: Context) -> Outcome:
    out = Outcome(measured={"warnings": [f"{w.code} {w.path}" for w in ctx.validation.warnings]})
    for e in ctx.validation.errors:
        overlap = e.code == "TRACK_OVERLAP" and e.path.startswith("/captions/")
        if e.code in _ELSEWHERE | _NOT_OURS or overlap:
            continue
        out.issues.append(ctx.issue("PLAN_INVALID", "plan_valid", f"{e.code} at {e.path}: {e.message}"))
    return out


def base_track_gaps(ctx: Context) -> Outcome:
    """A hole of a few frames is a mistake; a longer one is taken as the editor's choice and only listed."""
    m, lim = ctx.map, ctx.limits
    tracks = {t.track_id: t for t in ctx.plan.tracks}
    holes: dict[tuple[int, int], list[str]] = {}
    for g in ctx.validation.gaps:
        if tracks[g["track_id"]].index == 1:
            holes.setdefault((g["start"], g["end"]), []).append(g["track_id"])
    out = Outcome(measured={"planned_gaps": []})
    for (a, b), ids in sorted(holes.items()):
        open_picture = any(tracks[i].kind == "video" for i in ids) and any(
            r.top is None and r.start < b and a < r.end for r in m.pictures)
        open_sound = any(tracks[i].kind == "audio" for i in ids) and any(
            not r.spans and r.start < b and a < r.end for r in m.sounds)
        if not (open_picture or open_sound):
            continue                                       # another track fills it
        if b - a > lim.accidental_gap_max_frames:
            out.measured["planned_gaps"].append({"start": a, "end": b, "tracks": ids})
            continue
        what = " and ".join(w for w, on in (("no picture", open_picture), ("no sound", open_sound)) if on)
        out.issues.append(ctx.issue("SHORT_GAP", "base_track_gaps", f"{b - a} frame(s) with {what} on {', '.join(ids)}",
                                    frames=(a, b), confidence=0.9, data={"start": a, "end": b}))
    return out


def short_shots(ctx: Context) -> Outcome:
    shots = ctx.map.shots()
    if not shots:
        raise NotApplicable("the plan has no footage")
    limit = ctx.limits.short_shot_s * float(ctx.map.rate)
    out = Outcome(measured={"shots": len(shots), "shortest_frames": min(b - a for a, b, _ in shots)})
    for a, b, span in shots:
        if b - a < limit:
            code = "SHOT_FLASH" if b - a <= ctx.limits.flash_shot_frames else "SHOT_SHORT"
            out.issues.append(ctx.issue(code, "short_shots", f"the shot is visible for {b - a} frame(s)", frames=(a, b),
                                        segments=(span.segment.segment_id,), confidence=0.8))
    return out


# ----------------------------------------------------------------- captions
def _captions(ctx: Context):
    if not ctx.plan.captions:
        raise NotApplicable("the plan has no captions")
    if any(type(c.duration_frames) is not int or c.duration_frames < 1 or type(c.record_in) is not int
           for c in ctx.plan.captions):
        raise NotRun("a caption has no usable position")
    return sorted(ctx.plan.captions, key=lambda c: (c.record_in, c.caption_id))


def _span(c) -> tuple[int, int]:
    return c.record_in, c.record_in + c.duration_frames


def _tall(ctx: Context) -> bool:
    return ctx.plan.timeline.height > ctx.plan.timeline.width


def _spoken_cps(ctx: Context, c) -> float:
    """Letters per second of the speech a caption quotes, over all captions that share its lines; 0 when it is not known."""
    ref = c.transcript_ref
    if ref is None:
        return 0.0
    group = [x for x in ctx.plan.captions if (r := x.transcript_ref) and r.source_id == ref.source_id
             and r.start_frame < ref.end_frame and ref.start_frame < r.end_frame]
    whole = replace(c, transcript_ref=replace(ref, start_frame=min(x.transcript_ref.start_frame for x in group),
                                              end_frame=max(x.transcript_ref.end_frame for x in group)))
    heard = sum(b - a for a, b in _heard(ctx, whole)) / float(ctx.map.rate)
    # What was said, not what is shown: a text shown twice was spoken once, and more letters than the transcript has were never spoken.
    letters = sum(map(len, {" ".join(x.text.split()) for x in group}))
    if ctx.transcript and ref.source_id in ctx.transcript:
        a, b = whole.transcript_ref.start_frame, whole.transcript_ref.end_frame
        letters = min(letters, len(" ".join(" ".join(e["text"].split()) for e in ctx.transcript[ref.source_id]
                                            if e["start_frame"] < b and a < e["end_frame"])))
    return letters / heard if heard else 0.0


def caption_timing(ctx: Context) -> Outcome:
    lim, rate, out = ctx.limits, float(ctx.map.rate), Outcome()
    for c in _captions(ctx):
        seconds, chars = c.duration_frames / rate, len(" ".join(c.text.split()))
        cps = chars / seconds
        # `want` is comfortable, `least` only just inside the hard limits
        want = math.ceil(max(lim.caption_min_s, chars / lim.caption_target_cps) * rate)
        least = math.ceil(max(lim.caption_flash_s, chars / lim.caption_max_cps) * rate)
        found = []
        heard = _heard(ctx, c)
        # a longer caption must not outlast its words by more than caption_sync allows
        until = max((b for _, b in heard), default=0) + int(lim.caption_linger_max_s * rate) if heard else None
        if seconds < lim.caption_flash_s:
            found.append(("CAPTION_FLASH", f"on screen for {seconds:.2f} s"))
        elif seconds < lim.caption_min_s:
            found.append(("CAPTION_SHORT", f"on screen for {seconds:.2f} s, default minimum {lim.caption_min_s:g} s"))
        elif seconds > lim.caption_max_s:
            found.append(("CAPTION_LONG", f"on screen for {seconds:.2f} s, default maximum {lim.caption_max_s:g} s"))
        if lim.caption_max_cps < cps <= min(lim.caption_spoken_max_cps, 1.2 * _spoken_cps(ctx, c)):
            found.append(("CAPTION_FAST", f"{cps:.1f} characters per second, about as fast as it is spoken"))   # no room to show it longer
        elif cps > lim.caption_max_cps:
            found.append(("CAPTION_UNREADABLE", f"{cps:.1f} characters per second, limit {lim.caption_max_cps:g}"))
        elif cps > lim.caption_target_cps:
            found.append(("CAPTION_FAST", f"{cps:.1f} characters per second, target {lim.caption_target_cps:g}"))
        for code, evidence in found:
            hard = code in ("CAPTION_FLASH", "CAPTION_UNREADABLE")
            out.issues.append(ctx.issue(code, "caption_timing", evidence, frames=_span(c), captions=(c.caption_id,),
                                        data={"want_frames": want, "least_frames": least if hard else want,
                                              "latest_end": until}))
    return out


def caption_em(ctx: Context) -> float:
    t = ctx.plan.timeline
    return caption_size(t.width, t.height) * t.height


def text_lines(ctx: Context, text: str, em: float) -> tuple[int, int]:
    """(number of lines, letters in the longest one). The local renderer breaks lines itself, Resolve's Text+ shows
    them as written."""
    lim, t = ctx.limits, ctx.plan.timeline
    written = [len(line.strip()) for line in text.splitlines() if line.strip()] or [0]
    if ctx.backend != "local":
        return len(written), max(written)
    room = max(1, int(t.width * (1 - 2 * lim.text_wrap_margin) / (lim.text_char_width_em * em)))
    word = max(map(len, text.split()), default=0)
    return sum(max(1, math.ceil(n / room)) for n in written), max(word, min(room, max(written)))


def caption_lines(ctx: Context) -> Outcome:
    lim, out = ctx.limits, Outcome(measured={"method": "estimated from average letter widths"})
    longest = lim.caption_line_chars_tall if _tall(ctx) else lim.caption_line_chars_wide
    most = lim.caption_max_lines_tall if _tall(ctx) else lim.caption_max_lines_wide
    for c in _captions(ctx):
        count, width = text_lines(ctx, c.text, caption_em(ctx))
        if ctx.backend != "local" and width > longest:
            out.issues.append(ctx.issue("CAPTION_LINE_LONG", "caption_lines", f"a line of {width} characters, default "
                                        f"limit {longest}", frames=_span(c), captions=(c.caption_id,)))
        if count > most:
            out.issues.append(ctx.issue("CAPTION_TOO_MANY_LINES", "caption_lines", f"about {count} lines, default limit "
                                        f"{most}", frames=_span(c), captions=(c.caption_id,), confidence=0.7))
    return out


def caption_overlap(ctx: Context) -> Outcome:
    out = Outcome()
    for a, b in combinations(_captions(ctx), 2):
        over = _span(a)[1] - b.record_in
        if over > 0:
            out.issues.append(ctx.issue("CAPTION_OVERLAP", "caption_overlap",
                                        f"captions {a.caption_id} and {b.caption_id} are both on screen for "
                                        f"{min(over, b.duration_frames)} frame(s)",
                                        frames=(b.record_in, min(_span(a)[1], _span(b)[1])),
                                        captions=(a.caption_id, b.caption_id), data={
                                            "max_frames": ctx.limits.caption_overlap_fix_max_frames,
                                            "least_frames": math.ceil(max(
                                                ctx.limits.caption_flash_s, len(" ".join(a.text.split()))
                                                / ctx.limits.caption_max_cps) * float(ctx.map.rate))}))
    return out


def safe_area(ctx: Context) -> Outcome:
    """Estimated: a plan has no text geometry, so the box comes from edit_plan's placement defaults and an average
    letter width."""
    lim, t = ctx.limits, ctx.plan.timeline
    items = [(_span(c), c.text, caption_center(t.width, t.height), caption_em(ctx), {"captions": (c.caption_id,)})
             for c in ctx.plan.captions]
    items += [((a, b), s.title_text, TITLE_CENTERS[s.title_position], lim.title_size * min(t.width, t.height),
               {"segments": (s.segment_id,)})
              for a, b, s in ctx.map.titles]
    if not items:
        raise NotApplicable("the plan has no captions or titles")
    side, top, bottom = lim.safe_margins_tall if _tall(ctx) else lim.safe_margins_wide

    def outside(text: str, center: tuple[float, float], em: float, margins: tuple[float, float, float]) -> str:
        count, width = text_lines(ctx, text, em)
        half_w = width * lim.text_char_width_em * em / t.width / 2
        half_h = count * lim.text_line_height_em * em / t.height / 2
        (cx, cy), (side, top, bottom) = center, margins
        beyond = {"left": side - (cx - half_w), "right": cx + half_w - (1 - side),
                  "top": cy + half_h - (1 - top), "bottom": bottom - (cy - half_h)}
        return ", ".join(f"{k} by {v:.1%} of the frame" for k, v in beyond.items() if v > 0.0005)
    out = Outcome(measured={"method": "estimated from placement defaults, not measured in the picture"})
    for frames, text, center, em, ids in items:
        smallest = em / 2 if ctx.backend == "local" else em       # the local renderer shrinks text to half at most
        if over := outside(text, center, smallest, (0.0, 0.0, 0.0)):
            code, where = "TEXT_OUTSIDE_FRAME", "frame"
        elif over := outside(text, center, em, (side, top, bottom)):
            code, where = "TEXT_OUTSIDE_SAFE_AREA", "safe area"
        else:
            continue
        out.issues.append(ctx.issue(code, "safe_area", f"the estimated text box passes the {where}: {over}",
                                    frames=frames, confidence=0.6, **ids))
    return out


def _heard(ctx: Context, c) -> list[tuple[int, int]]:
    """Timeline ranges in which any part of the caption's quoted source range is heard, joined over short holes."""
    ref, rate, out = c.transcript_ref, ctx.map.rate, []
    if ref is None:
        return out
    for s in ctx.map.audio:
        if s.source.source_id != ref.source_id:
            continue
        first, end = half_open(s.segment)
        a, b = max(first, ref.start_frame), min(end, ref.end_frame)
        if a < b:
            scale = rate / to_rate(s.source.frame_rate).value
            out.append((s.start + math.floor((a - first) * scale), min(s.end, s.start + math.ceil((b - first) * scale))))
    joined: list[tuple[int, int]] = []
    for a, b in sorted(out):
        if joined and a - joined[-1][1] <= ctx.limits.caption_lead_max_s * rate:
            joined[-1] = (joined[-1][0], max(b, joined[-1][1]))
        else:
            joined.append((a, b))
    return joined


def caption_sync(ctx: Context) -> Outcome:
    """The caption is on screen while its quoted range is heard. The quoted range is the finest position the plan has:
    a caption that quotes a few words of a long range can still be early or late within that range."""
    lim, rate, out = ctx.limits, float(ctx.map.rate), Outcome()
    for c in _captions(ctx):
        if c.transcript_ref is None:
            continue                                       # plan_valid reports it
        (start, end), heard = _span(c), _heard(ctx, c)
        kw = {"frames": (start, end), "captions": (c.caption_id,)}
        together = [(a, b) for a, b in heard if a < end and start < b]
        if not heard:
            out.issues.append(ctx.issue("CAPTION_NOT_HEARD", "caption_sync",
                                        "the quoted source range is nowhere in the edit's sound", **kw))
        elif not together:
            where = ", ".join(f"{a} to {b - 1}" for a, b in heard)
            out.issues.append(ctx.issue("CAPTION_OUT_OF_SYNC", "caption_sync",
                                        f"the quoted words are heard at frames {where}, not while the caption is shown", **kw))
        else:
            lead, linger = (together[0][0] - start) / rate, (end - together[-1][1]) / rate
            if lead > lim.caption_lead_max_s or linger > lim.caption_linger_max_s:
                out.issues.append(ctx.issue("CAPTION_SYNC_LOOSE", "caption_sync", f"the caption starts {lead:.2f} s before "
                                            f"and ends {linger:.2f} s after its quoted words (negative = inside)", **kw))
    return out


def captions_quote_transcript(ctx: Context) -> Outcome:
    captions = _captions(ctx)
    if ctx.transcript is None:
        raise NotRun(ctx.transcript_problem)
    missing = {c.transcript_ref.source_id for c in captions if c.transcript_ref} - set(ctx.transcript)
    out = Outcome()
    for e in ctx.validation.errors:
        n = _index(e.path)
        if e.code == "CAPTION_NOT_QUOTED" and n is not None:
            c = ctx.plan.captions[n]
            out.issues.append(ctx.issue(e.code, "captions_quote_transcript", e.message, frames=_span(c),
                                        captions=(c.caption_id,)))
    if missing and not out.issues:
        raise NotRun(f"there is no transcript of source(s) {', '.join(sorted(missing))}")
    return out


# ----------------------------------------------------------------- dialogue
def _uncovered(start: int, end: int, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out, at = [], start
    for a, b in ranges:                                    # sorted by start
        if a > at:
            out.append((at, min(a, end)))
        at = max(at, b)
        if at >= end:
            break
    if at < end:
        out.append((at, end))
    return [(a, b) for a, b in out if b > a]


def _only_a_pause(ctx: Context, span: Span, rate: float, piece: tuple[int, int], kept: tuple[int, int]) -> bool | None:
    """Is the removed piece clearly quieter than the kept speech of the same entry? None = cannot be measured."""
    def windows(a: int, b: int):
        sig = ctx.file_signal(span.source, a / rate, (b - a) / rate, "audio")
        return None if sig is None else sig
    removed, speech = windows(*piece), windows(*kept)
    level = speech.active_level(ctx.limits.silence_dbfs) if speech else None
    if removed is None or level is None:
        return None
    return max((w.rms_db for w in removed.windows), default=-120.0) < level - ctx.limits.pause_below_speech_db


def dialogue_sentences(ctx: Context) -> Outcome:
    """A transcript entry that is only partly used was cut. What was removed may be a pause; the original decides."""
    spans = [s for s in ctx.map.audio if s.segment.purpose == "dialogue"]
    if not spans:
        raise NotApplicable("the plan has no dialogue")
    if ctx.transcript is None:
        raise NotRun(ctx.transcript_problem)
    out = Outcome(measured={"sources_without_transcript": [], "removed_pauses": 0})
    for sid in sorted({s.source.source_id for s in spans}):
        entries = ctx.transcript.get(sid)
        if entries is None:
            out.measured["sources_without_transcript"].append(sid)
            continue
        mine = sorted((s for s in spans if s.source.source_id == sid), key=lambda s: half_open(s.segment))
        ranges = [half_open(s.segment) for s in mine]
        rate = float(to_rate(mine[0].source.frame_rate).value)
        slack = ctx.limits.sentence_cut_tolerance_s * rate
        for e in entries:
            a, b = e["start_frame"], e["end_frame"]
            holes = _uncovered(a, b, ranges)
            if not e["text"].strip() or not holes or (b - a) - sum(y - x for x, y in holes) <= slack:
                continue                                   # complete, or not used apart from a sliver
            kept = max(((max(a, x), min(b, y)) for x, y in ranges), key=lambda r: r[1] - r[0])
            for x, y in holes:
                if y - x <= slack:
                    continue
                quiet = _only_a_pause(ctx, mine[0], rate, (x, y), kept)
                if quiet:
                    out.measured["removed_pauses"] += 1
                    continue
                code = ("SENTENCE_START_REMOVED" if x == a else
                        "SENTENCE_END_REMOVED" if y == b else "SENTENCE_INNER_CUT")
                # the segment that touches the hole: the one starting after it, else the one ending before it
                if x == a:
                    span = min((s for s, r in zip(mine, ranges) if r[0] >= y), key=lambda s: half_open(s.segment)[0])
                    at = span.start
                else:
                    span = max((s for s, r in zip(mine, ranges) if r[1] <= x), key=lambda s: half_open(s.segment)[1])
                    at = span.end - 1
                text = " ".join(e["text"].split())
                text = text if len(text) <= 100 else text[:97] + "..."
                out.issues.append(ctx.issue(
                    code, "dialogue_sentences", f"{(y - x) / rate:.2f} s of the transcript entry \"{text}\" are not in "
                    f"the edit (source {sid}, frames {x} to {y - 1})" + ("" if quiet is False else
                    "; whether they hold speech could not be measured"), frames=(at, at + 1),
                    segments=(span.segment.segment_id,), confidence=0.75 if quiet is False else 0.5))
    if len(out.measured["sources_without_transcript"]) == len({s.source.source_id for s in spans}):
        raise NotRun("there is no transcript of any dialogue source")
    return out


def music_against_speech(ctx: Context) -> Outcome:
    """Average level of the original plus planned gain, over the frames where both are heard."""
    lim = ctx.limits
    music = [s for s in ctx.map.audio if s.segment.purpose == "music"]
    speech = [s for s in ctx.map.audio if s.segment.purpose == "dialogue"]
    pairs = [(m, d) for m in music for d in speech if m.start < d.end and d.start < m.end]
    if not pairs:
        raise NotApplicable("no music is planned under speech")

    def level(span: Span, a: int, b: int) -> float | None:
        sig = ctx.source_signal(span, a, b, "audio")
        value = sig.active_level(lim.silence_dbfs) if sig else None
        return None if value is None else value + (span.segment.audio_gain_db or 0)
    out, worst, unknown = Outcome(measured={"pairs": len(pairs)}), {}, 0
    for m, d in pairs:
        a, b = max(m.start, d.start), min(m.end, d.end)
        loud, words = level(m, a, b), level(d, a, b)
        if loud is None or words is None:
            unknown += 1
        elif m.segment.segment_id not in worst or loud - words > worst[m.segment.segment_id][0]:
            worst[m.segment.segment_id] = (loud - words, a, b, d.segment.segment_id)
    for mid, (above, a, b, did) in worst.items():
        if above > -lim.music_below_speech_db:
            code = "MUSIC_LOUDER_THAN_SPEECH" if above >= 0 else "MUSIC_CLOSE_TO_SPEECH"
            out.issues.append(ctx.issue(code, "music_against_speech", f"the music is {abs(above):.1f} dB "
                                        f"{'above' if above >= 0 else 'below'} the speech of {did} on average",
                                        frames=(a, b), segments=(mid,), confidence=0.7, data={
                                            "gain_down_db": math.ceil(above + lim.music_below_speech_db),
                                            "segments": [mid]}))
    out.measured["not_measurable"] = unknown
    if unknown and not out.issues:
        raise NotRun(f"the originals of {unknown} of {len(pairs)} overlaps could not be measured")
    return out


# ------------------------------------------------------ rights and originals
def rights_cleared(ctx: Context) -> Outcome:
    foreign = [s for s in ctx.plan.sources if s.origin != "creator_recording"]
    if not foreign:
        raise NotApplicable("every source is the creator's own recording")
    out = Outcome(measured={"sources": {s.source_id: s.rights for s in foreign}})
    for e in ctx.validation.errors:
        if e.code == "ASSET_RIGHTS_NOT_CLEARED":
            sid = ctx.plan.sources[_index(e.path)].source_id
            used = tuple(s.segment_id for s in ctx.plan.segments if s.source_id == sid)
            out.issues.append(ctx.issue("RIGHTS_NOT_CLEARED", "rights_cleared", e.message, segments=used))
    return out


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def originals_unchanged(ctx: Context) -> Outcome:
    if not ctx.verify_sources:
        raise NotRun("switched off by the caller (verify_sources=False)")
    out = Outcome(measured={"files": len(ctx.plan.sources)})
    for s in ctx.plan.sources:
        used = tuple(g.segment_id for g in ctx.plan.segments if g.source_id == s.source_id)
        if not os.path.isfile(s.path):
            out.issues.append(ctx.issue("ORIGINAL_MISSING", "originals_unchanged",
                                        f"the file of source {s.source_id} is not there", segments=used))
            continue
        try:
            digest = _sha256(s.path)
        except OSError as exc:
            raise NotRun(f"source {s.source_id} could not be read ({type(exc).__name__})") from None
        if digest != s.content_hash:
            out.issues.append(ctx.issue("ORIGINAL_CHANGED", "originals_unchanged", f"source {s.source_id} has sha256 "
                                        f"{digest[:12]}..., the plan was made from {s.content_hash[:12]}...",
                                        segments=used))
    return out
