"""Which concepts may become a short. Every refusal has a code and a reason; what could not be decided is a flag.

The evidence is the brief (roles, attribution, context) and the transcript (words, segment borders). Word-list and
punctuation rules are heuristics: "nothing found" is never reported as "checked and fine".
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Mapping, Sequence

from creative_director import depends_on_context
from edit_plan import Rate
from edit_plan.frames import FrameRate, seconds_to_frames, to_rate

from .model import Reason, ShortsConfig

ALIGN_FRAMES = 2            # brief seconds and transcript frames may round differently by this much
RUN_ON_S = 1.0              # speech this soon after an unfinished sentence probably continues it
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
        return sum(s.end - s.start for s in self.spans)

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
    """State of both borders of `entries[first..last]`: 'complete', 'cut' or 'unknown'."""
    if not any(_ending(e.text) == "complete" for e in entries):
        return "unknown", "unknown"         # this transcript has no usable punctuation
    near = RUN_ON_S * float(rate.value)
    opening = entries[first].text.lstrip(" \"'([\u00bb\u201e\u201c")
    lower = opening[:1].islower()
    if first == 0:
        start = "unknown" if lower else "complete"
    elif _ending(entries[first - 1].text) == "complete":
        start = "complete"
    elif lower and entries[first].start - entries[first - 1].end <= near:
        start = "cut"
    else:
        start = "unknown"
    end = _ending(entries[last].text)
    if end == "open":
        runs_on = last + 1 < len(entries) and entries[last + 1].start - entries[last].end <= near
        end = "cut" if runs_on else "unknown"
    return start, end


# ----------------------------------------------------------------------------- one range

def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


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
             transcript: Mapping[str, Sequence[Entry]], cfg: ShortsConfig) -> tuple[Candidate | None, list[Reason]]:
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
            reasons.append(Reason("SENTENCE_CUT", f"the {where} of {ref['start_s']:g}-{ref['end_s']:g} s falls inside a "
                                                  "sentence"))
        if spans and span.start < spans[-1].end:            # both handles reach into the same pause
            span = Span(spans[-1].end, span.end, span.speech_start, span.speech_end, span.entries)
        spans.append(span)
    if len(spans) != len(ranges):
        return None, reasons
    if any("unknown" in s for s in states):
        flags.append(Reason("SENTENCE_UNKNOWN", "the punctuation does not show whether the clip starts and ends with "
                                                "whole sentences"))
    spoken = _norm(" ".join(e.text for s in spans for e in s.entries))
    for mid in concept["moment_ids"]:
        if _norm(by_id[mid]["excerpt"]) not in spoken:
            reasons.append(Reason("TRANSCRIPT_MISMATCH", f"the words of moment {mid} are not in this transcript; the "
                                                         "brief was made from another version"))
    if assessment != "dependency_detected" and depends_on_context(spans[0].entries[0].text):
        reasons.append(Reason("CONTEXT_DEPENDENCY", "the first words refer to something said earlier (word list)"))

    # -- length
    frames = sum(s.end - s.start for s in spans)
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
                return round(float((done + max(0, frame - s.start)) / source.rate.value), 3)
            done += s.end - s.start
        return None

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
