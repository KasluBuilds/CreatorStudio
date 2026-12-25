"""The result for people: a readable summary, and marks to confirm in the shape of the pipeline's moments file."""
from __future__ import annotations

import re

from creative_director.inputs import clean_text

from .model import VERSION, SegmentSignals, StorySignals

SHOWN = 15
MARKS = 12
MIN_SCORE = 0.25


def _plain(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>#])", r"\\\1", " ".join(clean_text(text).split()))


def _bare(words: str, limit: int = 120) -> str:
    """Words inside a sentence of ours: other quotation marks are left out, so where the quote ends stays clear."""
    text = " ".join(re.sub("[\"\u201c\u201d\u201e\u00ab\u00bb]", "", clean_text(words)).split())
    return text if len(text) <= limit else text[:limit].rstrip() + " [...]"


def _why(s: SegmentSignals, limit: int = 6) -> str:
    seen = sorted((e for e in s.evidence if e.adds.keys() - {"needs_context"} or not e.adds), key=lambda e: -max(e.adds.values(), default=0))
    return "; ".join(f"{e.rule.replace('_', ' ')}: '{_bare(', '.join(e.words))}'" + (f" ({_bare(e.note)})" if e.note else "") for e in seen[:limit])


def suggest_marks(signals: StorySignals, *, limit: int = MARKS, all_lines: bool = False) -> list[dict]:
    """Rows for the pipeline's `annotations` file, in input order: the `limit` highest ranked lines that have a kind.

    They are suggestions of word rules. The pipeline treats every mark as a judgement and may leave unmarked lines out of the edit, so a person has to
    confirm them first. `all_lines` adds the creator's other lines without a kind (the pipeline skips those), to be filled in by a person; where the rules
    could not decide between kinds, the rationale says so."""
    chosen = {s.index for s in [s for s in signals.ranked() if s.kind and s.score >= MIN_SCORE][:limit]}
    rows = []
    for s in signals.segments:
        if s.state != "ranked" or (s.index not in chosen and not all_lines):
            continue
        row = {"source_id": s.source_id, "start_s": s.start_s, "end_s": s.end_s, "text": s.text}
        if s.index in chosen:
            # one line, no double quotation marks: the Creative Director refuses text that could pass for a new quotation
            row |= {"kind": s.kind, "annotator": f"model:story_signals/{VERSION}", "confidence": s.confidence, "rationale": f"found by word rules, not judged: {_why(s)}"[:1900]}
        else:
            row |= {"kind": None, "annotator": "human:<name>", "confidence": 0.9, "rationale": f"undecided: {_bare(s.question)} {_why(s)}"[:1900] if s.question else ""}
        rows.append(row)
    return rows


def _list(title: str, rows: list[str], none: str = "Nothing found.") -> list[str]:
    more = [f"- ... and {len(rows) - SHOWN} more in the full result"] if len(rows) > SHOWN else []
    return ["", f"## {title}", "", *([f"- {r}" for r in rows[:SHOWN]] or [none]), *more]


def to_markdown(signals: StorySignals) -> str:
    ranked = signals.ranked()
    left = [s for s in signals.segments if s.state != "ranked"]

    def at(r) -> str:
        return f"{_plain(r['source_id'])} {r['start_s']:.1f} s"

    def line(s: SegmentSignals) -> str:
        kind = f"{s.kind.replace('_', ' ')}, confidence {s.confidence:.2f}" if s.kind else _plain(s.question).rstrip(".") if s.question else "no kind suggested"
        parts = ", ".join(f"{k.replace('_', ' ')} {v:.2f}" for k, v in s.scores.items() if v)
        return f"**{s.rank}.** {_plain(s.source_id)} {s.start_s:.1f}-{s.end_s:.1f} s: \"{_plain(s.text)}\"  \n  {kind}. {parts or 'no signal'}.  \n  {_plain(_why(s))}"
    best = {k: sorted((s for s in ranked if s.scores[k] > 0), key=lambda s: (-s.scores[k] * (1 - 0.5 * s.scores["needs_context"]), s.rank))[:3] for k in ("hook", "payoff")}
    out = ["# Story signals", "", f"Found by word rules (story_signals {signals.version}). Nothing here was understood, watched or listened to, and nothing was removed: "
           f"{len(signals.segments)} lines, {len(ranked)} ranked, {len(left)} not ranked.", *(["", *[f"- {n}" for n in signals.notes]] if signals.notes else [])]
    out += _list("To be settled by a person", [_plain(a) for a in signals.ask], "Nothing.")
    out += _list("Highest ranked lines", [line(s) for s in ranked if s.score > 0])
    for k, title in (("hook", "Strongest openings"), ("payoff", "Strongest payoffs")):
        out += _list(title, [f"{_plain(s.source_id)} {s.start_s:.1f} s ({s.scores[k]:.2f}): \"{_plain(s.text)}\"" for s in best[k]])
    out += _list("Questions", [f"{at(q)}: \"{_plain(q['words'])}\" - {q['state'].replace('_', ' ')}" + (f" at {q['answer']['start_s']:.1f} s" if q["answer"] else "") + f"; {_plain(q['why'])}" for q in signals.questions])
    out += _list("Announced", [f"{at(p)}: {_plain(', '.join(p['announced']) or p['words'])} - {p['state'].replace('_', ' ')}" + (f", {at(p['where'])}" if p["where"] else "") + f"; {_plain(p['why'])}" for p in signals.promises])
    out += _list("Possible callbacks", [f"{at(c['setup'])} and {at(c['payoff'])}: {_plain(', '.join(w[1] for w in c['shared_words']))} (confidence {c['confidence']:.2f})" for c in signals.callbacks])
    out += _list("Said more than once", [f"{'; '.join(f'{_plain(s)} {a:.1f} s' for s, a, _ in r['times'])}: " + (f"better at {signals.segments[r['better']].start_s:.1f} s, because {r['why']}" if r["better"] is not None else r["question"])
                                         for r in signals.repeats])
    out += _list("Sections", [f"{x['section']}. {at(x)} to {x['end_s']:.1f} s, {x['lines']} lines: {_plain(', '.join(x['frequent_words'])) or 'no word returns'}" for x in signals.sections])
    out += _list("Changes of section", [f"{t['from_section']} to {t['to_section']}, {at(t['before'])}: {t['note']}" for t in signals.transitions], "There is one section per recording.")
    pace = signals.pacing
    out += _list("Pace", ([f"median {pace['median_words_per_s']} words per second"] if pace.get("median_words_per_s") else []) + [f"{at(r)}: {r['seconds']:.0f} s without a break" for r in pace.get("long_stretches", [])]
                 + [f"{at(u)}: {u['pace']}, {u['against_median']:.1f} times the median" for u in pace.get("unusual", [])])
    out += _list("Where a picture may help", [f"{at(p)}: " + ", ".join(f"{w['names']} \"{_plain(w['words'])}\"" for w in p["why"]) for p in signals.pictures])
    out += _list("Not ranked", [f"{_plain(s.source_id)} {s.start_s:.1f} s, \"{_plain(s.text)}\": {_plain(s.reason)}" for s in left], "Every line was ranked.")
    return "\n".join(out) + "\n"
