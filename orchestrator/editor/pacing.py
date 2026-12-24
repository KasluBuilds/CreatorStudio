"""Pacing inside one chosen range: which silences are tightened, which repeated takes are cut, and why.

The rules only ever remove whole stretches between transcript entries, or a whole first take together with the pause
after it. They never touch the inside of an entry and never change the order. When evidence is missing or the material
might be deliberate, nothing is cut and the reason is recorded.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

from edit_plan.frames import FrameRate

from .inputs import Entry
from .model import EditorConfig, Log
from .text import classify_repeat, fillers, inner_restart, tokens

# The brief has no "emotional" kind; annotators can only say so with "other". Everything that is not plainly
# informational is therefore protected, including kinds this code does not know yet.
UNPROTECTED_KINDS = frozenset({"central_statement", "question", "opinion", "explanation"})
MIN_PAUSE_S = Fraction(1, 2)            # shorter gaps are normal speech rhythm and not worth a record
MIN_GAIN_S = Fraction(1, 5)             # a cut that removes less than this costs more than it gives
UNEXPLAINED_SOUND_S = Fraction(2, 5)    # sound inside a gap beyond this is "something happens here" (0.1 s windows)
MIN_CUT_GAP_S = Fraction(1, 5)          # without audio data, a take is only cut where the transcript leaves this gap


@dataclass(frozen=True)
class Span:
    """A source range `[start, end)` that must be left alone, with the reason."""
    start: int
    end: int
    why: str
    conditional: bool = False           # the brief allows tightening "if audio shows it is dead air"
    is_pause: bool = False

    def touches(self, a: int, b: int) -> bool:
        return self.start < b and a < self.end


@dataclass(frozen=True)
class SourceContext:
    """Everything the pacing rules know about one source."""
    source_id: str
    rate: FrameRate
    duration: int                                   # frames of the file
    entries: Sequence[Entry]
    quiet: Sequence[tuple[int, int]] | None         # None = the audio of this source was not measured
    protected: Sequence[Span]                       # moments whose timing carries the meaning
    named_pauses: Sequence[Span]                    # pauses the brief lists under `preserve`
    moments: Sequence[Span]                         # every moment of the brief (never cut as a "repeat")

    def seconds(self, n: int) -> Fraction:
        return Fraction(n) / self.rate.value

    def count(self, seconds: float | Fraction) -> int:
        """Whole frames nearest to a duration (config values; exact for the decimal text of the float)."""
        return round((seconds if isinstance(seconds, Fraction) else Fraction(repr(seconds))) * self.rate.value)

    def protection(self, a: int, b: int) -> Span | None:
        return next((p for p in self.protected if p.touches(a, b)), None)

    def named(self, a: int, b: int) -> Span | None:
        return next((p for p in self.named_pauses if p.touches(a, b)), None)

    def quiet_in(self, a: int, b: int) -> tuple[tuple[int, int] | None, int]:
        """(longest measured quiet stretch inside [a, b), frames of [a, b) that are NOT quiet)."""
        parts = [(max(a, lo), min(b, hi)) for lo, hi in self.quiet or () if lo < b and a < hi]
        return (max(parts, key=lambda p: (p[1] - p[0], -p[0]), default=None),
                (b - a) - sum(y - x for x, y in parts))


def secs(v: Fraction) -> str:
    return f"{float(v):.2f} s"


def edit_range(ctx: SourceContext, entries: Sequence[Entry], start: int, end: int, cfg: EditorConfig, item: str,
               decisions: Log, suggestions: Log) -> list[tuple[int, int]]:
    """Kept parts of `[start, end)`; `entries` are the transcript entries inside it, in order."""
    removed: list[tuple[int, int]] = []
    dropped: set[int] = set()
    texts = Counter(tuple(tokens(e.text)) for e in ctx.entries)
    for i, first in enumerate(entries):
        for j in range(i + 1, min(i + 4, len(entries))):
            found = classify_repeat(first.text, entries[j].text)
            n = len(tokens(first.text))
            if found is None or (j > i + 1 and n < 4) or (n < 2 and found[0] != "exact"):
                continue                        # one shared opening word, or a short line that comes back later
            cut, why, evidence = _judge_repeat(ctx, entries, i, j, found, start, cfg, texts)
            where = dict(source_id=ctx.source_id, source_in=first.start, source_out=entries[j].end, brief_item_id=item)
            if cut is None:
                suggestions.add("repeat", "suggested", f"possible repeated take, kept: {why}", evidence, 0.4, **where)
            else:
                removed.append(cut)
                dropped.add(i)
                decisions.add("repeat", "cut", f"first take removed, the complete version right after it is kept: {why}",
                              evidence, 0.75 if ctx.quiet is not None else 0.6,
                              **{**where, "source_in": cut[0], "source_out": cut[1]})
            break
    reach = start
    for k, (left, right) in enumerate(zip(entries, entries[1:])):
        reach = max(reach, left.end)
        if k not in dropped and right.start - reach >= ctx.count(MIN_PAUSE_S):
            cut = _judge_pause(ctx, reach, right.start, cfg, item, decisions, suggestions)
            if cut:
                removed.append(cut)
    _report_only(ctx, [e for i, e in enumerate(entries) if i not in dropped], cfg, item, suggestions)
    return _kept(start, end, removed, entries, dropped)


def _kept(start, end, removed, entries, dropped) -> list[tuple[int, int]]:
    """Complement of the removed parts. A leftover without any kept entry joins the removal, so no sliver of
    silence is left between two cuts."""
    words = [(e.start, e.end) for i, e in enumerate(entries) if i not in dropped]
    out, at = [], start
    for a, b in sorted(removed) + [(end, end)]:
        if a > at and (not removed or any(x < a and at < y for x, y in words)):
            out.append((at, a))
        at = max(at, b)
    return out


# ----------------------------------------------------------------------------- repeated takes

def _judge_repeat(ctx, entries, i, j, found, start, cfg, texts):
    """(range to cut or None, reason, evidence) for `entries[j]` repeating `entries[i]`."""
    first, second = entries[i], entries[j]
    kind, why = found
    gap = second.start - first.end
    evidence = [f"transcript entries {first.index} and {second.index}: {why}", f"{secs(ctx.seconds(max(gap, 0)))} apart"]
    n = len(tokens(first.text))
    no = None
    if j != i + 1:
        no = "other speech lies between the two lines"
    elif kind == "similar":
        no = why
    elif not cfg.cut_restarts:
        no = "cutting restarts is switched off"
    elif kind == "restart" and n < cfg.restart_min_words:
        no = f"only {n} word(s) match, too few to tell a restart from ordinary speech"
    elif kind == "exact" and n < cfg.exact_repeat_min_words:
        no = "a short line said twice is usually emphasis"
    elif kind == "exact" and texts[tuple(tokens(first.text))] > 2:
        no = "the line returns more than twice, which looks like a deliberate refrain"
    elif first.speaker != second.speaker:
        no = "the two lines have different speaker labels"
    elif ctx.seconds(gap) > Fraction(repr(cfg.repeat_max_gap_s)):
        no = "the lines are too far apart to be one restarted sentence"
    elif ctx.quiet is not None and any(2 * ctx.quiet_in(e.start, e.end)[1] < e.end - e.start for e in (first, second)):
        no = "the audio is mostly quiet where the transcript puts these words; speech engines sometimes invent repeats"
    if no is None:
        hit = ctx.protection(first.start, second.start + 1) or next(
            (m for m in ctx.moments if m.touches(first.start, first.end)), None) or ctx.named(first.end, second.start)
        if hit:
            no = f"it touches material the brief singles out ({hit.why})"
    if no is None:
        h = ctx.count(cfg.kept_pause_s) // 2
        before = max([start] + [e.end for e in entries[:i]])
        out, problem_out = (start, None) if i == 0 else _cut_point(ctx, before, first.start, h)
        back, problem_back = _cut_point(ctx, first.end, second.start, h)
        no = problem_out or problem_back
        if no is None and i and (ctx.named(before, first.start) or ctx.protection(before - 1, first.start)) and \
                (out - before) + (second.start - back) < first.start - before:
            no = "the pause before it must stay as it is and would get shorter"
        if no is None:
            evidence.append("cut points lie in measured quiet" if ctx.quiet is not None else
                            "audio was not measured; cut points lie in gaps of the transcript")
            return (out, back), why, evidence
    return None, no, evidence


def _cut_point(ctx: SourceContext, a: int, b: int, handle: int) -> tuple[int, str | None]:
    """A frame `handle` before `b`, inside the gap [a, b) and inside measured quiet when there is a measurement."""
    if b - a < ctx.count(MIN_CUT_GAP_S):
        return b, "there is no clear gap between the words to cut in"
    lo, hi = a, b
    if ctx.quiet is not None:
        q, loud = ctx.quiet_in(a, b)
        if q is None:
            return b, "the audio is not quiet where the cut would be"
        if ctx.seconds(loud) > UNEXPLAINED_SOUND_S:
            return b, "something audible happens between the lines"
        lo, hi = q
    return min(max(b - handle, lo), hi), None


# ----------------------------------------------------------------------------- pauses

def _judge_pause(ctx, a, b, cfg, item, decisions, suggestions) -> tuple[int, int] | None:
    length = ctx.seconds(b - a)
    where = dict(source_id=ctx.source_id, source_in=a, source_out=b, brief_item_id=item)
    evidence = [f"transcript: no words for {secs(length)}"]
    measured = ctx.quiet is not None
    quiet, loud = ctx.quiet_in(a, b) if measured else ((a, b), 0)
    evidence.append(f"audio: {secs(ctx.seconds(b - a - loud))} of it measured quiet" if measured else "audio: not measured")

    def keep(reason: str, confidence: float = 0.9) -> None:
        decisions.add("pause", "kept", reason, evidence, confidence, **where)

    guard = ctx.protection(a - 1, b + 1)         # one frame wider: the pause directly before or after the moment
    named = ctx.named(a, b)
    if guard:
        return keep(f"timing around {guard.why} is part of it")
    if named:
        if named.conditional and measured and quiet and ctx.seconds(loud) <= UNEXPLAINED_SOUND_S:
            suggestions.add("pause", "suggested", f"{named.why}: the audio is quiet, so by the brief's own note this may be "
                            f"dead air; tightening to {cfg.kept_pause_s:g} s would save "
                            f"{secs(length - Fraction(repr(cfg.kept_pause_s)))}. Check the picture first", evidence, 0.5, **where)
        return keep(f"the brief lists it to preserve ({named.why})")
    if measured and ctx.seconds(loud) > UNEXPLAINED_SOUND_S:
        return keep(f"{secs(ctx.seconds(loud))} of sound here is not in the transcript; nobody has said what happens, so it "
                    f"stays", 0.8)
    threshold = cfg.pause_threshold_s if measured else cfg.transcript_only_threshold_s
    keep_s = cfg.kept_pause_s if measured else cfg.transcript_only_kept_s
    if threshold is None:
        return keep("only the transcript shows a gap; without audio data pauses are not touched")
    if length <= Fraction(repr(threshold)):
        return keep(f"not longer than {threshold:g} s" + ("" if measured else ", the stricter limit without audio data"))
    half = ctx.count(keep_s) // 2
    lo, hi = max(a + half, quiet[0]), min(b - half, quiet[1])
    if ctx.seconds(hi - lo) < MIN_GAIN_S:
        return keep("the part that could go is too short to be worth a cut")
    evidence.append("picture: not analysed")
    decisions.add("pause", "tightened", f"{secs(length)} of dead air reduced to {secs(ctx.seconds((lo - a) + (b - hi)))}",
                  evidence, 0.8 if measured else 0.5, **{**where, "source_in": lo, "source_out": hi})
    return lo, hi


# ----------------------------------------------------------------------------- reported, never cut

def _report_only(ctx, entries, cfg, item, suggestions) -> None:
    for e in entries:
        where = dict(source_id=ctx.source_id, source_in=e.start, source_out=e.end, brief_item_id=item)
        said = fillers(e.text)
        if said:
            suggestions.add("filler", "suggested", f"filler words, kept: {', '.join(said)}. Fillers are part of how the "
                            "creator speaks; some of these can also be ordinary words", (f"transcript entry {e.index}",),
                            0.4, **where)
        twice = inner_restart(e.text)
        if twice:
            suggestions.add("repeat", "suggested", f"possible restart inside one line, kept ({len(twice.split())} words said "
                            "twice): cuts never fall inside a transcript entry", (f"transcript entry {e.index}",), 0.4, **where)
        quiet, _ = ctx.quiet_in(e.start, e.end)
        if quiet and ctx.seconds(quiet[1] - quiet[0]) > Fraction(repr(cfg.pause_threshold_s)):
            suggestions.add("pause", "suggested", f"{secs(ctx.seconds(quiet[1] - quiet[0]))} of measured quiet inside one "
                            "transcript entry, kept: cuts never fall inside an entry", (f"transcript entry {e.index}",),
                            0.4, **{**where, "source_in": quiet[0], "source_out": quiet[1]})
