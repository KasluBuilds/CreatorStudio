"""The transcript in, StorySignals out. Same input, same result; no network, no model."""
from __future__ import annotations

import bisect
import math
import statistics
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from creative_director.inputs import MaterialError, Segment

from . import structure as S
from . import words as W
from .model import ASK, CAP, DECIDE, SIGNALS, Evidence, SegmentSignals, SignalsError, StorySignals

PART = {"importance": 0.8, "payoff": 0.8, "hook": 0.6, "emotion": 0.5}     # how much a signal can add to the score
CONTEXT_COST = 0.25             # of the score, for a line that cannot stand alone
WORSE_TAKE = 0.5
UNREVIEWED = 0.9                # recognised words may be wrong
PAUSE_BEFORE_S = 0.8
LOUDER_DB = 6.0
LAUGH_AFTER_S = 2.0
TOO_CLOSE = 0.85                # two kinds this close are not decided
SHOWS = ("states_a_result", "draws_a_conclusion", "shows_something")


def analyse(segments: Sequence[Mapping[str, Any]], *, gaps: Mapping[str, Sequence[Mapping[str, Any]]] | None = None, levels: Sequence[float | None] | None = None,
            creator: str = "creator") -> StorySignals:
    """`segments`: rows of `production.material.segments`. `gaps`: {source_id: [{start_s, end_s, kind: "quiet"}]}, as `quiet_gaps` gives.
    `levels`: loudness in dB, one per segment, None where not measured. `creator`: the speaker value that means the creator."""
    if not isinstance(creator, str) or not creator.strip():
        raise SignalsError("creator must be the speaker value that means the creator: text that is not empty")
    segments = list(segments)
    if levels is not None and len(levels) != len(segments):
        raise SignalsError(f"levels has {len(levels)} values for {len(segments)} segments")
    levels = [_level(v, n) for n, v in enumerate(levels or [None] * len(segments))]
    out = StorySignals()
    lines: list[S.Line] = []
    seen: dict[str, int] = {}
    for n, row in enumerate(segments):
        try:
            s = Segment.from_any(row)
        except (MaterialError, TypeError, AttributeError) as exc:
            raise SignalsError(f"segment {n}: {exc}") from exc
        if s.segment_id in seen:
            raise SignalsError(f"segment {n} is the same place as segment {seen[s.segment_id]}: {s.segment_id}")
        seen[s.segment_id] = n
        words = row.get("text") if isinstance(row, Mapping) else getattr(row, "text", None)
        if not isinstance(words, str):
            raise SignalsError(f"segment {n} has no text")
        text = W.Text(words)
        x = S.Line(n, s.source_id, s.start_s, s.end_s, text, s.speaker, s.speaker == creator and bool(text.words))
        lines.append(x)
        why = "" if x.creator else (str(isinstance(row, Mapping) and row.get("not_used_because") or "") or "nobody has said who speaks here") if s.speaker is None \
            else "somebody else speaks here" if s.speaker != creator else "only a sound note, no words" if text.raw.strip() else "no words"
        out.segments.append(SegmentSignals(n, s.source_id, s.start_s, s.end_s, text.raw, s.speaker, s.verification, "ranked" if x.creator else "not_ranked", why))
    if not any(x.creator for x in lines):
        out.notes.append("no line is attributed to the creator, so nothing is ranked" if lines else "there are no segments")
    if not lines:
        return out
    order = {src: n for n, src in enumerate(dict.fromkeys(x.source_id for x in lines))}
    lines.sort(key=lambda x: (order[x.source_id], x.start_s, x.end_s, x.index))
    _prepare(lines, gaps or {})
    ix = S.Index.of(lines)

    hits = [_rules(x) if x.creator else [] for x in lines]
    shows = [any(r.name in SHOWS for r, _ in h) for h in hits]
    out.repeats, same = S.repeats(ix)
    out.questions = S.questions(ix, same)
    out.promises = S.promises(ix, same, shows)
    out.callbacks = S.callbacks(ix, same)
    out.sections, out.transitions = S.sections(ix)
    out.pacing = S.pacing(ix)
    out.pictures = S.pictures(ix)
    _score(out, ix, hits, levels)
    _ask(out)
    _notes(out, lines, segments, levels, gaps)
    return out


def _level(v: Any, n: int) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or math.isnan(v):
        raise SignalsError(f"levels[{n}] is not a number of dB")
    return float(v) if math.isfinite(v) else None           # silence measures as -inf


def _prepare(lines: list[S.Line], gaps: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
    groups = defaultdict(list)
    for x in lines:
        groups[x.source_id].append(x)
    for source, xs in groups.items():
        long = [x for x in xs if len(x.text.words) >= 4] or xs
        punctuated = sum(any(c in x.text.raw for c in ".!?\u2026") for x in long) >= 0.4 * len(long)
        lang = W.language([w for x in xs for w, _, _ in x.text.words])
        try:
            quiet: list[tuple[float, float]] = []
            for a, b in sorted((float(g["start_s"]), float(g["end_s"])) for g in gaps.get(source, ()) if g.get("kind", "quiet") == "quiet"):
                if quiet and a <= quiet[-1][1]:
                    quiet[-1] = (quiet[-1][0], max(b, quiet[-1][1]))
                else:
                    quiet.append((a, b))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise SignalsError(f"gaps of {source}: {type(exc).__name__}: {exc}") from exc
        ends = [b for _, b in quiet]
        before = None
        for x in xs:
            x.text.lang = x.text.lang or lang
            x.punctuated, x.lang, x.question = punctuated, lang, x.text.question(punctuated)
            inside = []
            for a, b in quiet[bisect.bisect_right(ends, x.start_s):]:
                if a >= x.end_s:
                    break
                inside.append((max(a, x.start_s), min(b, x.end_s)))
            x.inner_quiet = [q for q in inside if q[0] > x.start_s and q[1] < x.end_s]
            if before is not None:
                x.before_s = max(0.0, x.start_s - before)
                if source in gaps:                          # the sound decides, where it was measured
                    lo, x.measured, x.before_s = before - 0.3, True, 0.0
                    for a, b in quiet[bisect.bisect_right(ends, lo):]:
                        if a >= x.start_s + 0.3:
                            break
                        x.before_s = max(x.before_s, min(b, x.start_s + 0.3) - max(a, lo))
            before = max(before or 0.0, x.end_s)


def _rules(x: S.Line) -> list[tuple[W.Rule, str]]:
    return [(r, found) for r in W.RULES if (found := x.text.find(r.pattern, r.negatable))]


def _join(weights) -> float:
    left = 1.0
    for w in weights:
        left *= 1 - w
    return 1 - left


def _score(out: StorySignals, ix: S.Index, hits: list[list[tuple[W.Rule, str]]], levels: list[float | None]) -> None:
    lines = ix.lines
    count = Counter(s for x in lines if x.creator for s in x.text.stems)
    topics = {s for s, n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:10] if n >= 3}
    heard = [levels[x.index] for x in lines if x.creator and levels[x.index] is not None]
    usual = statistics.median(heard) if len(heard) >= 5 else None
    answers = {q["answer"]["line"]: q for q in reversed(out.questions) if q["answer"]}
    kept = {p["where"]["line"]: p for p in reversed(out.promises) if p["state"] == "shown"}
    setups = {c["setup"]["line"]: c for c in reversed(out.callbacks)}
    payoffs = {c["payoff"]["line"]: c for c in reversed(out.callbacks)}
    worse = {n: r for r in out.repeats if r["better"] is not None for n in r["lines"] if n != r["better"]}

    for p, x in enumerate(lines):
        if not x.creator:
            continue
        seg, kinds = out.segments[x.index], defaultdict(list)

        def add(rule, words: str | list[str], adds, note="", kind=None, weight=0.0, at=x):
            seg.evidence.append(Evidence(rule, (words,) if isinstance(words, str) else tuple(words), at.source_id, at.start_s, at.end_s, adds, note))
            if kind:
                kinds[kind].append(weight)
        whole = x.text.raw.strip()
        for r, found in hits[p]:
            add(r.name, found, dict(r.adds), kind=r.kind, weight=r.kind_weight)
        if x.text.laughter:
            add("laughter", x.text.quote(*x.text.laughter), {"emotion": 0.6}, "a note in the transcript", "humor_or_reaction", 0.7)
        if x.question:
            sure = "?" in x.question
            add("asks_a_question", x.question, {"hook": 0.35 if sure else 0.2, "importance": 0.1}, "" if sure else "no question mark: the first words only look like a question",
                "question", 0.8 if sure else 0.45)
        if cry := x.text.sentence("!"):
            add("exclamation_mark", cry, {"emotion": 0.2})
        about = [s for s in x.text.stems if s in topics]
        if about:
            add("about_the_main_topic", x.quote(x.text.stems[s] for s in about[:4]), {"importance": 0.12 if len(about) == 1 else 0.22},
                "words that return through the recording", "central_statement", 0.1 if len(about) == 1 else 0.2)
        if (q := answers.get(x.index)) and (q["lines_later"] > 1 or q["confidence"] >= 0.3):
            far = q["lines_later"] > S.NEAR_LINES
            add("answers_a_question", whole, {"payoff": 0.4 if far else 0.25, "importance": 0.1}, f"asked at {q['start_s']:.1f} s: {q['words']}", "reveal" if far else "explanation", 0.3)
        if a := kept.get(x.index):
            add("shows_what_was_announced", whole, {"payoff": 0.4, "importance": 0.15}, f"announced at {a['start_s']:.1f} s: {', '.join(a['announced'])}", "reveal", 0.3)
        if c := setups.get(x.index):
            add("words_return_later", [w[0] for w in c["shared_words"]], {"importance": 0.1}, f"again at {c['payoff']['start_s']:.1f} s", "callback_setup", c["confidence"])
        if c := payoffs.get(x.index):
            add("words_from_earlier", [w[1] for w in c["shared_words"]], {"payoff": 0.2}, f"first at {c['setup']['start_s']:.1f} s", "callback_payoff", c["confidence"])
        after = lines[p + 1] if p + 1 < len(lines) and lines[p + 1].source_id == x.source_id else None
        if after and after.start_s - x.end_s <= LAUGH_AFTER_S:
            laugh = after.text.quote(*after.text.laughter) if after.text.laughter else after.text.find(_LAUGH.pattern)
            if laugh:
                add("laughter_follows", laugh, {"emotion": 0.4}, f"said by {after.speaker or 'an unknown speaker'}, right after this line", "humor_or_reaction", 0.45, after)
        if usual is not None and levels[x.index] is not None and levels[x.index] - usual >= LOUDER_DB:
            add("louder_than_usual", whole, {"emotion": 0.3}, f"{levels[x.index] - usual:.0f} dB above the creator's median", "humor_or_reaction", 0.15)
        if (x.before_s or 0) >= PAUSE_BEFORE_S and any(e.adds.keys() & {"emotion", "payoff"} for e in seg.evidence):
            add("pause_before", whole, {"emotion": 0.1, "payoff": 0.1}, f"{x.before_s:.1f} s " + ("of measured quiet" if x.measured else "between transcript times"))
        _context(x, lines[p - 1] if p and lines[p - 1].source_id == x.source_id else None, add)

        total = {k: round(_join(e.adds.get(k, 0.0) for e in seg.evidence), 3) for k in SIGNALS}
        score = _join(PART[k] * total[k] for k in PART) * (1 - CONTEXT_COST * total["needs_context"])
        if r := worse.get(x.index):
            better = out.segments[r["better"]]
            add("better_take_exists", whole, {}, f"at {better.start_s:.1f} s of {better.source_id}: {r['why']}")
            score *= WORSE_TAKE
        seg.scores, seg.score = total, round(score, 4)
        _kind(seg, kinds)
    ranked = sorted((x for x in lines if x.creator), key=lambda x: -out.segments[x.index].score)       # equal scores stay in recording order
    for n, x in enumerate(ranked, 1):
        out.segments[x.index].rank = n


_LAUGH = next(r for r in W.RULES if r.name == "laughter")


def _context(x: S.Line, before: S.Line | None, add) -> None:
    if place := W.opener(x.text, x.lang):
        add("opens_by_pointing_back", x.text.quote(*place), {"needs_context": 0.45})
    if back := x.text.find(W.POINTS_BACK):
        add("refers_to_earlier", back, {"needs_context": 0.4})
    whole = x.text.raw.strip()
    first = x.text.raw[x.text.words[0][1]]
    if before and x.punctuated and first.islower() and before.text.words and before.text.end == "open":
        add("continues_a_sentence", whole, {"needs_context": 0.4}, "the line before has no sentence end and this one starts with a small letter")
    if x.text.end == "broken" or (x.punctuated and x.text.end == "open"):
        add("does_not_end", whole, {"needs_context": 0.25}, "no sentence end")
    if len(x.text.words) < 3:
        add("very_short", whole, {"needs_context": 0.3}, f"{len(x.text.words)} word(s)")


def _kind(seg: SegmentSignals, kinds: dict[str, list[float]]) -> None:
    sure = UNREVIEWED if seg.verification != "reviewed" else 1.0
    found = sorted(((round(CAP * _join(w) * sure, 3), k) for k, w in kinds.items()), key=lambda t: (-t[0], t[1]))
    if not found:
        return
    seg.confidence = found[0][0]
    close = len(found) > 1 and found[1][0] >= TOO_CLOSE * found[0][0]
    if found[0][0] >= DECIDE and not close:
        seg.kind, rest = found[0][1], found[1:]
    else:
        rest = found
        names = ", ".join(k.replace("_", " ") for c, k in found[:3] if c >= ASK)
        seg.question = f"Which is it: {names} or none of these? The words alone do not settle it." if names else None
    seg.alternatives = [{"kind": k, "confidence": c} for c, k in rest[:3]]


def _ask(out: StorySignals) -> None:
    for p in out.promises:
        if p["state"] == "open":
            out.ask.append(f"{p['source_id']} {p['start_s']:.1f} s announces something ({', '.join(p['announced'])}) and {p['why']}. Is it shown, or should the announcement go?")
    for q in out.questions:
        if q["state"] == "no_answer":
            out.ask.append(f"{q['source_id']} {q['start_s']:.1f} s asks \"{q['words']}\" and nothing follows. Is it meant for the viewer?")
    for r in out.repeats:
        if r["question"]:
            out.ask.append(f"{', '.join(f'{s} {a:.1f} s' for s, a, _ in r['times'])}: {r['question']}")


def _notes(out: StorySignals, lines: list[S.Line], rows, levels, gaps) -> None:
    mine = [x for x in lines if x.creator]
    if not mine:
        return
    note = out.notes.append
    raw = sum(out.segments[x.index].verification != "reviewed" for x in mine)
    if raw:
        note(f"{raw} of {len(mine)} ranked lines were not reviewed by a person; the rules may have matched wrongly recognised words")
    if any(not x.punctuated for x in mine):
        note("a recording has no punctuation: questions, exclamations and unfinished sentences are found less often there")
    if len(mine) < 5:
        note(f"only {len(mine)} line(s) by the creator: a rank says little")
    if all(v is None for v in levels):
        note("no sound levels were given; a raised voice is not considered")
    if not gaps:
        note("no quiet gaps were given; pauses come from transcript times")
    silent = sum(not out.segments[x.index].evidence for x in mine)
    if silent:
        note(f"no rule found anything in {silent} of {len(mine)} ranked lines; that does not mean they are unimportant")
