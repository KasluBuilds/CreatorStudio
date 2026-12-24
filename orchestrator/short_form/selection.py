"""Which concepts may become a short. Every refusal has a code and a reason; what could not be decided is a flag.

The evidence is the brief (roles, attribution, context) and the transcript (words, segment borders). Word-list and
punctuation rules are heuristics: "nothing found" is never reported as "checked and fine".
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any, Mapping, Sequence

from creative_director import depends_on_context
from edit_plan import Rate
from edit_plan.frames import FrameRate, seconds_to_frames, to_rate

from .model import Reason, ShortsConfig

ALIGN_FRAMES = 2            # brief seconds and transcript frames may round differently by this much
RUN_ON_S = 1.0              # speech this soon after an unfinished sentence probably continues it
MIN_CUT_S = 0.2             # a pause is not cut for less than this: the picture jump would cost more than it gains
NEAR_DUPLICATE = 0.8        # share of equal words above which two shorts say the same thing
LATE_HOOK_S = 3.0

_ENDED = re.compile(r"[.!?][\"'\u00bb\u00ab\u201c\u201d\u2019)\]]*$")
_TRAILING_OFF = re.compile(r"(?:\.\.\.|\u2026)[\"'\u00bb\u00ab\u201c\u201d\u2019)\]]*$")
_SOUND_NOTE = re.compile(r"\[[^\]]*\]|\([^)]*\)")


@dataclass(frozen=True)
class Entry:
    start: int
    end: int
    text: str
    word_starts: tuple[int, ...] | None = None      # one frame per word of `text.split()`, if the transcript has them
    speaker: str | None = None                      # only if the transcript row names one


@dataclass(frozen=True)
class Source:
    source_id: str
    path: str
    rate: FrameRate
    rate_value: Rate
    duration_frames: int
    content_hash: str
    size: tuple[int, int]               # as displayed


@dataclass(frozen=True)
class Span:
    """One range of a concept in source frames. `speech_*` are transcript borders, `start`/`end` include handles."""
    start: int
    end: int
    speech_start: int
    speech_end: int
    entries: tuple[Entry, ...]
    removed: tuple[tuple[int, int], ...] = ()       # silence inside the span that is left out, in order

    @property
    def frames(self) -> int:
        return self.at(self.end)

    def at(self, frame: int) -> int:
        """Frames of the short between the start of the span and source frame `frame`."""
        return frame - self.start - sum(max(0, min(b, frame) - a) for a, b in self.removed if a < frame)

    def pauses(self, min_frames: int) -> list[tuple[int, int]]:
        """The stretches of at least `min_frames` between the transcript entries in which none of them speaks."""
        out, reach = [], self.speech_start
        for e in self.entries:
            if e.start - reach >= min_frames:
                out.append((reach, e.start))
            reach = max(reach, e.end)
        return out


@dataclass
class Candidate:
    concept: Mapping[str, Any]
    source: Source
    spans: tuple[Span, ...]
    score: float
    checks: dict[str, Any]
    platforms: list[dict[str, Any]]
    flags: list[Reason] = field(default_factory=list)

    @property
    def concept_id(self) -> str:
        return self.concept["concept_id"]

    @property
    def frames(self) -> int:
        return sum(s.frames for s in self.spans)

    @property
    def words(self) -> list[str]:
        return " ".join(e.text for s in self.spans for e in s.entries).casefold().split()


def exact(seconds: float) -> Fraction:
    return Fraction(repr(float(seconds)))


def to_frames(seconds: float, rate: FrameRate, rounding: str) -> int:
    return seconds_to_frames(exact(seconds), rate, rounding)


# ----------------------------------------------------------------------------- sentences

def _ending(text: str) -> str:
    """'complete' | 'open' | 'unknown' for the end of a text."""
    t = text.strip()
    if not _ENDED.search(t):
        t = _SOUND_NOTE.sub(" ", t).strip()
    if not t or _TRAILING_OFF.search(t):
        return "unknown"
    return "complete" if _ENDED.search(t) else "open"


def sentence_state(entries: Sequence[Entry], first: int, last: int, rate: FrameRate) -> tuple[str, str]:
    """State of both borders of `entries[first..last]`: 'complete', 'cut' or 'unknown'.

    In a transcript with punctuation an opening whose previous sentence has no end is 'cut' even after a pause or with
    a capital letter: "Nobody would ever say that" / "Croatia has terrible workshops" must not start at "Croatia"."""
    if not any(_ending(e.text) == "complete" for e in entries):
        return "unknown", "unknown"         # this transcript has no usable punctuation
    near = RUN_ON_S * float(rate.value)
    before = next((e for e in reversed(entries[:first]) if _SOUND_NOTE.sub(" ", e.text).strip()), None)
    if before is None:                      # nothing was said before it, so nothing can be cut off
        opening = entries[first].text.lstrip(" \"'([\u00bb\u201e\u201c")
        start = "unknown" if opening[:1].islower() else "complete"
    else:
        start = "complete" if _ending(before.text) == "complete" else "cut"
    end = _ending(entries[last].text)
    if end == "open":
        runs_on = last + 1 < len(entries) and entries[last + 1].start - entries[last].end <= near
        end = "cut" if runs_on else "unknown"
    return start, end


# ----------------------------------------------------------------------------- one range

def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _segment_frames(segment_id: str, rate: FrameRate) -> tuple[int, int]:
    """Frames of a brief segment. Its id is `<source>@<start>-<end>` in seconds (creative_director.inputs.Segment)."""
    a, b = segment_id.rpartition("@")[2].split("-")
    return seconds_to_frames(Fraction(a), rate, "floor"), seconds_to_frames(Fraction(b), rate, "ceil")


def _same_segments(ids: Sequence[str], entries: Sequence[Entry], rate: FrameRate) -> str | None:
    """None if the transcript entries are exactly the segments the brief was made from, else what differs."""
    try:
        wanted = [_segment_frames(i, rate) for i in ids]
    except (ValueError, ArithmeticError):
        return "the brief's segment ids carry no times"
    if len(wanted) != len(entries):
        return f"the brief knows {len(wanted)} segment(s) there, the transcript has {len(entries)}"
    for sid, (a, b), e in zip(ids, wanted, entries):
        if abs(a - e.start) > ALIGN_FRAMES or abs(b - e.end) > ALIGN_FRAMES:
            return f"segment {sid} has other times in the transcript"
    return None


def shorten_pauses(span: Span, quiet: Sequence[tuple[int, int]], keep_after: Sequence[int], rate: FrameRate,
                   cfg: ShortsConfig) -> Span:
    """Leave out the middle of long pauses, only where no transcript entry speaks AND the sound was measured as quiet.

    `quiet` is disjoint and in source frames; `keep_after` are the ends of moments whose following beat the brief wants
    to keep."""
    kept = to_frames(cfg.kept_pause_s, rate, "ceil")
    least = max(1, to_frames(MIN_CUT_S, rate, "ceil"))
    out = []
    for a, b in span.pauses(to_frames(cfg.max_pause_s, rate, "floor") + 1):
        if any(abs(a - k) <= ALIGN_FRAMES for k in keep_after):
            continue
        inner = (a + kept // 2, b - (kept - kept // 2))
        cut = max(((max(inner[0], q0), min(inner[1], q1)) for q0, q1 in quiet), key=lambda c: c[1] - c[0], default=(0, 0))
        if cut[1] - cut[0] >= least:
            out.append(cut)
    return replace(span, removed=tuple(out))


def resolve_span(ref: Mapping[str, Any], entries: Sequence[Entry], source: Source, cfg: ShortsConfig,
                 reasons: list[Reason], flags: list[Reason]) -> tuple[Span | None, tuple[str, str]]:
    """The brief's seconds -> whole transcript entries plus handles that stop at neighbouring speech."""
    rate = source.rate
    a, b = to_frames(ref["start_s"], rate, "floor"), to_frames(ref["end_s"], rate, "ceil")
    label = f"{ref['start_s']:g}-{ref['end_s']:g} s"
    touching = [i for i, e in enumerate(entries) if min(e.end, b) > max(e.start, a)]
    inside = [i for i in touching if entries[i].start >= a - ALIGN_FRAMES and entries[i].end <= b + ALIGN_FRAMES]
    partly = [i for i in touching if i not in inside
              and min(entries[i].end, b) - max(entries[i].start, a) > ALIGN_FRAMES]
    if partly:
        reasons.append(Reason("SENTENCE_CUT", f"the range {label} starts or ends inside a transcript segment"))
        return None, ("cut", "cut")
    if not inside:
        reasons.append(Reason("TRANSCRIPT_MISMATCH", f"the transcript has no speech in the range {label}"))
        return None, ("unknown", "unknown")
    first, last = inside[0], inside[-1]
    s0, s1 = entries[first].start, max(entries[i].end for i in inside)
    if abs(s0 - a) > ALIGN_FRAMES or abs(s1 - b) > ALIGN_FRAMES:
        reasons.append(Reason("TRANSCRIPT_MISMATCH", f"the range {label} does not match whole transcript segments"))
        return None, ("unknown", "unknown")
    difference = _same_segments(ref["segment_ids"], [entries[i] for i in inside], rate)
    if difference:
        reasons.append(Reason("TRANSCRIPT_MISMATCH", f"in the range {label}, {difference}; the brief was made from another "
                                                     "version"))
        return None, ("unknown", "unknown")
    if s1 > source.duration_frames:
        reasons.append(Reason("RANGE_OUT_OF_SOURCE", f"the range {label} ends after the source's last frame"))
        return None, ("unknown", "unknown")
    before = max((e.end for e in entries[:first]), default=0)
    after = min((e.start for e in entries[last + 1:]), default=source.duration_frames)
    if before > s0 + ALIGN_FRAMES or after < s1 - ALIGN_FRAMES:
        flags.append(Reason("NEIGHBOUR_OVERLAPS", f"another transcript segment overlaps the edge of {label}; its speech "
                                                  "will be heard"))
    start = min(s0, max(before, s0 - to_frames(cfg.handle_before_s, rate, "floor")))
    end = max(s1, min(after, source.duration_frames, s1 + to_frames(cfg.handle_after_s, rate, "floor")))
    span = Span(start, end, s0, s1, tuple(entries[i] for i in inside))
    return span, sentence_state(entries, first, last, rate)


# ----------------------------------------------------------------------------- one concept

def _check_attribution(concept, moments: Sequence[Mapping[str, Any]], reasons: list[Reason]) -> str:
    """The brief labels its moments; for the segments between them it only has a warning text on the concept."""
    ranges = concept["ranges"]
    ids = {i for r in ranges for i in r["segment_ids"]}
    touching = [m for m in moments if ids & set(m["ref"]["segment_ids"])]
    wrong = [m for m in touching if m["attribution"] != "creator"]
    warned = [w for w in concept["warnings"] if "not attributed to the creator" in w]
    if wrong or warned or not touching:
        what = warned[0] if warned else (", ".join(f"{m['moment_id']} is '{m['attribution']}'" for m in wrong)
                                         or "no moment of the brief covers it")
        reasons.append(Reason("NOT_CREATOR_SPEECH", f"speech in the span is not attributed to the creator ({what})"))
        return "refused"
    covered = {i for m in touching for i in m["ref"]["segment_ids"]}
    return "every segment is a creator moment" if ids <= covered else "creator moments, and no warning in the brief"


def _check_words(concept, by_id: Mapping[str, Mapping[str, Any]], spans: Sequence[Span], known, creators,
                 reasons: list[Reason], flags: list[Reason]) -> None:
    """Every segment's words and voice against what the brief was made from.

    A brief quotes only its moments. The words of the segments between them can only be compared if the caller supplies
    the material; otherwise that gap is a flag."""
    ids = [i for r in concept["ranges"] for i in r["segment_ids"]]
    entry = dict(zip(ids, (e for s in spans for e in s.entries)))       # resolve_span made sure that they correspond
    for sid, e in entry.items():
        if e.speaker is not None and e.speaker not in creators:
            reasons.append(Reason("NOT_CREATOR_SPEECH", f"the transcript names {e.speaker!r} as the speaker of {sid}"))
        elif known is not None and sid in known and known[sid][1] not in creators:
            reasons.append(Reason("NOT_CREATOR_SPEECH", f"the material names {known[sid][1]!r} as the speaker of {sid}"))
    quoted: set[str] = set()
    wrong: list[str] = []
    for mid in concept["moment_ids"]:
        own = by_id[mid]["ref"]["segment_ids"]
        quoted.update(own)
        if _norm(" ".join(entry[i].text for i in own if i in entry)) != _norm(by_id[mid]["excerpt"]):
            wrong.append(f"moment {mid}")
    if known is not None:
        wrong += [f"segment {i}" for i, e in entry.items() if i not in known or _norm(known[i][0]) != _norm(e.text)]
    elif set(ids) - quoted:
        flags.append(Reason("WORDS_NOT_CONFIRMED", f"the brief does not quote {len(set(ids) - quoted)} of {len(ids)} segments, "
                                                   "so changed words there would not be noticed (pass `material`)"))
    if wrong:
        reasons.append(Reason("TRANSCRIPT_MISMATCH", f"the words of {', '.join(wrong)} differ from this transcript; the "
                                                     "brief was made from another version"))


def _platform_fit(cfg: ShortsConfig, seconds: Fraction, rate: FrameRate) -> list[dict[str, Any]]:
    out = []
    for p in cfg.platforms:
        issues = []
        if tuple(p.size.value) != (cfg.width, cfg.height):
            issues.append(Reason("SIZE_MISMATCH", f"needs {p.size.value[0]}x{p.size.value[1]}, the short is "
                                                  f"{cfg.width}x{cfg.height}"))
        if seconds < exact(p.min_duration_s.value):
            issues.append(Reason("TOO_SHORT", f"{float(seconds):.2f} s is below {p.min_duration_s.value:g} s"))
        if seconds > exact(p.max_duration_s.value):
            issues.append(Reason("TOO_LONG", f"{float(seconds):.2f} s is over {p.max_duration_s.value:g} s"))
        fps = p.frame_rate_range.value
        if fps and not exact(fps[0]) <= rate.value <= exact(fps[1]):
            issues.append(Reason("FRAME_RATE", f"{float(rate.value):g} fps is outside {fps[0]}-{fps[1]} fps"))
        cautions = []
        if p.caution_over_s and seconds > exact(p.caution_over_s.value):
            cautions.append(f"over {p.caution_over_s.value:g} s: {p.caution_over_s.note}")
        out.append({"platform": p.key, "ok": not issues, "issues": issues, "cautions": cautions})
    return out


def _score(cfg, concept, hook_at: float | None, assessment: str, seconds: float) -> tuple[float, dict[str, float]]:
    lo, hi = cfg.ideal_duration_s
    fit = seconds / lo if seconds < lo else hi / seconds if seconds > hi else 1.0
    parts = {"hook": 0.0 if hook_at is None else 0.25 if hook_at <= LATE_HOOK_S else 0.15,
             "payoff": 0.25,
             "context": 0.20 if assessment == "none_detected" else 0.05,
             "duration_fit": round(0.15 * fit, 4),
             "confidence": round(0.15 * concept["confidence"], 4)}
    return round(sum(parts.values()), 4), parts


def evaluate(concept: Mapping[str, Any], moments: Sequence[Mapping[str, Any]], sources: Mapping[str, Source],
             transcript: Mapping[str, Sequence[Entry]], cfg: ShortsConfig, quiet: Mapping[str, Sequence[tuple[int, int]]],
             known: Mapping[str, tuple[str, str | None]] | None, creators: frozenset[str]) -> tuple[Candidate | None, list[Reason]]:
    """`known`: segment id -> (text, speaker) of the material the brief was made from, if the caller supplied it."""
    reasons: list[Reason] = []
    flags: list[Reason] = []
    by_id = {m["moment_id"]: m for m in moments}
    ranges, check = concept["ranges"], concept["standalone"]

    source_ids = list(dict.fromkeys(r["source_id"] for r in ranges))
    if len(source_ids) != 1:
        return None, [Reason("SEVERAL_SOURCES", "the concept joins ranges of several recordings; their order in time is "
                                                "not known, so joining them could change the meaning")]
    source, entries = sources.get(source_ids[0]), transcript.get(source_ids[0])
    if source is None:
        return None, [Reason("SOURCE_UNAVAILABLE", f"source {source_ids[0]!r} is not in the inventory as a usable "
                                                   "creator recording with picture, sound and size (see problems)")]
    if not entries:
        return None, [Reason("NO_TRANSCRIPT", f"there is no usable transcript of {source_ids[0]!r}")]

    # -- own hook, payoff, context, voice
    hook, payoff = by_id.get(concept["hook_moment_id"]), by_id.get(concept["payoff_moment_id"])
    if payoff is None:
        reasons.append(Reason("NO_PAYOFF", "the concept names no payoff"))
    if hook is None:
        (reasons if cfg.require_hook else flags).append(Reason("NO_HOOK", "nothing in the opening works as a hook"))
    assessment = check["context_assessment"]
    if assessment == "dependency_detected":
        reasons.append(Reason("CONTEXT_DEPENDENCY", "; ".join(check["issues"]) or "it depends on missing context"))
    elif assessment != "none_detected":
        flags.append(Reason("CONTEXT_UNKNOWN", "nobody could tell whether the clip is understandable on its own"))
    attribution = _check_attribution(concept, moments, reasons)

    # -- whole segments, whole sentences
    spans: list[Span] = []
    states: list[tuple[str, str]] = []
    for ref in ranges:
        span, state = resolve_span(ref, entries, source, cfg, reasons, flags)
        states.append(state)
        if span is None:
            continue
        if "cut" in state:
            where = " and ".join(n for n, s in zip(("start", "end"), state) if s == "cut")
            reasons.append(Reason("SENTENCE_CUT", f"the {where} of {ref['start_s']:g}-{ref['end_s']:g} s is, or may be, "
                                                  "inside a sentence"))
        if spans and span.start < spans[-1].end:            # both handles reach into the same pause
            span = Span(spans[-1].end, span.end, span.speech_start, span.speech_end, span.entries)
        spans.append(span)
    if len(spans) != len(ranges):
        return None, reasons
    if any("unknown" in s for s in states):
        flags.append(Reason("SENTENCE_UNKNOWN", "the punctuation does not show whether the clip starts and ends with "
                                                "whole sentences"))
    _check_words(concept, by_id, spans, known, creators, reasons, flags)
    if assessment != "dependency_detected" and depends_on_context(spans[0].entries[0].text):
        reasons.append(Reason("CONTEXT_DEPENDENCY", "the first words refer to something said earlier (word list)"))

    # -- length
    ends = [to_frames(by_id[m]["ref"]["end_s"], source.rate, "ceil") for m in by_id
            if any(note.startswith(f"{m}:") for note in concept["preserve"])]
    spans = [shorten_pauses(s, quiet.get(source.source_id, ()), ends, source.rate, cfg) for s in spans]
    frames = sum(s.frames for s in spans)
    seconds = Fraction(frames) / source.rate.value
    fits = _platform_fit(cfg, seconds, source.rate)
    if seconds < exact(cfg.min_duration_s):
        reasons.append(Reason("TOO_SHORT", f"{float(seconds):.2f} s is below the configured {cfg.min_duration_s:g} s"))
    elif seconds > exact(cfg.max_duration_s):
        reasons.append(Reason("TOO_LONG", f"{float(seconds):.2f} s is over the configured {cfg.max_duration_s:g} s; "
                                          "shortening it is an editorial decision"))
    elif not any(f["ok"] for f in fits):
        reasons.append(Reason("NO_PLATFORM", "; ".join(f"{f['platform']}: {i.message}" for f in fits for i in f["issues"])))
    if reasons:
        return None, reasons

    jumps = []
    for a, b in zip(spans, spans[1:]):
        left_out = [e for e in entries if e.start >= a.speech_end - ALIGN_FRAMES and e.end <= b.speech_start + ALIGN_FRAMES]
        jumps.append({"source_from_frame": a.end, "source_to_frame": b.start, "speech_segments_left_out": len(left_out)})
    if jumps:
        flags.append(Reason("JUMP", f"{len(jumps)} jump(s) in the recording: check that joining the parts does not change "
                                    "the meaning"))
    if len({r["verification"] for r in ranges} | {"reviewed"}) > 1:
        flags.append(Reason("TRANSCRIPT_NOT_REVIEWED", "the words come from unreviewed speech recognition"))
    for text in (*check["issues"], *check["uncertainties"], *concept["warnings"]):
        flags.append(Reason("BRIEF_NOTE", text))

    def at(moment) -> float | None:
        """Seconds from the start of the short to the moment."""
        if moment is None:
            return None
        frame, done = to_frames(moment["ref"]["start_s"], source.rate, "floor"), 0
        for s in spans:
            if s.start - ALIGN_FRAMES <= frame < s.end:
                return round(float((done + s.at(max(s.start, frame))) / source.rate.value), 3)
            done += s.frames
        return None

    shortened = [{"source_from_frame": a, "source_to_frame": b, "removed_s": round(float((b - a) / source.rate.value), 3)}
                 for s in spans for a, b in s.removed]
    if shortened:
        flags.append(Reason("PAUSE_SHORTENED", f"{len(shortened)} silent pause(s) cut down; the picture jumps there"))
    hook_at = at(hook)
    if hook is not None and (hook_at is None or hook_at > LATE_HOOK_S):
        flags.append(Reason("LATE_HOOK", "the hook does not come in the first seconds"))
    score, parts = _score(cfg, concept, hook_at, assessment, float(seconds))
    checks = {
        "score": {"total": score, "parts": parts},
        "hook": {"moment_id": concept["hook_moment_id"], "at_s": hook_at, "excerpt": hook["excerpt"] if hook else None},
        "payoff": {"moment_id": concept["payoff_moment_id"], "at_s": at(payoff), "excerpt": payoff["excerpt"]},
        "context": {"assessment": assessment, "basis": "word-list heuristic, not a verification"},
        "attribution": {"speaker": "creator", "basis": attribution},
        "sentence_complete": {"state": "unknown" if any("unknown" in s for s in states) else "complete",
                              "basis": "punctuation of the transcript",
                              "ranges": [{"start": s[0], "end": s[1]} for s in states]},
        "transcript": {"reviewed": all(r["verification"] == "reviewed" for r in ranges),
                       "verification": sorted({r["verification"] for r in ranges})},
        "duration": {"frames": frames, "seconds": round(float(seconds), 3),
                     "platforms": {f["platform"]: f["ok"] for f in fits}},
        "jumps": jumps,
        "pauses_shortened": shortened,
        "promotes_long_form": concept["promotes_long_form"],
    }
    return Candidate(concept, source, tuple(spans), score, checks, fits, flags), []


# ----------------------------------------------------------------------------- against each other

def duplicate_of(c: Candidate, chosen: Sequence[Candidate]) -> Reason | None:
    for o in chosen:
        if o.source.source_id == c.source.source_id and any(
                min(a.speech_end, b.speech_end) - max(a.speech_start, b.speech_start) > ALIGN_FRAMES
                for a in c.spans for b in o.spans):
            return Reason("DUPLICATE", f"it uses the same footage as {o.concept_id}, which scores higher or is not "
                                       "promotional")
        if difflib.SequenceMatcher(None, c.words, o.words, autojunk=False).ratio() >= NEAR_DUPLICATE:
            return Reason("DUPLICATE", f"it says nearly the same words as {o.concept_id}")
    return None


def promotional_allowance(independent: int, share: float) -> int:
    """How many promotional shorts may join `independent` others so that they stay within `share` of the total."""
    s = Fraction(repr(share))
    return int(s * independent / (1 - s))


def source_rate(rate: Mapping[str, Any]) -> tuple[Rate, FrameRate]:
    r = Rate(rate["num"], rate.get("den", 1))
    return r, to_rate(r)
