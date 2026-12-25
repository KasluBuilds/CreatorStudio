"""What belongs together across the whole recording: questions and answers, announcements, callbacks, takes, sections, pace.

Lines are compared through lists of the lines that hold a word, never every line with every other, so the work grows with the length.
"""
from __future__ import annotations

import bisect
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Iterable, Sequence

from editor.text import fillers, tokens

from . import words as W
from .model import CAP

NEAR_LINES = 3                  # an answer is looked for in this many next lines, and later only where rare words of the question return
RARE_LINES = 12                 # a word in more lines than this says nothing about one certain other line
CALLBACK_GAP_S = 30.0           # as in the Creative Director
MAX_CALLBACKS = 10
SAME_TAKE = 0.75                # share of equal word stems, in order
BLOCK = 6                       # lines on each side of a possible change of topic
MIN_SECTION = 6                 # lines; shorter parts are not worth a section and too short to compare
LONG_PAUSE_S = 2.0
BREAK_S = 0.7                   # a shorter gap does not interrupt a stretch of speech
LONG_STRETCH_S = 45.0
FAST, SLOW = 1.4, 0.6           # against the speaker's own median


@dataclass
class Line:
    index: int                  # position in the input
    source_id: str
    start_s: float
    end_s: float
    text: W.Text
    speaker: str | None
    creator: bool
    punctuated: bool = False    # the recording's text has punctuation at all
    lang: str | None = None
    question: str | None = None
    before_s: float | None = None       # quiet since the line before; None for the first
    measured: bool = False              # ... from the sound, not from transcript times
    inner_quiet: list[tuple[float, float]] = field(default_factory=list)

    def quote(self, places: Iterable[tuple[int, int]]) -> list[str]:
        return [self.text.quote(*p) for p in places]


@dataclass
class Index:
    lines: list[Line]                       # source after source, each in time order
    holds: dict[str, list[int]]             # stem -> positions in `lines`
    by_source: dict[str, list[int]]

    @classmethod
    def of(cls, lines: list[Line]) -> "Index":
        holds, by_source = defaultdict(list), defaultdict(list)
        for p, x in enumerate(lines):
            by_source[x.source_id].append(p)
            for s in x.text.stems:
                holds[s].append(p)
        return cls(lines, dict(holds), dict(by_source))

    def rare(self, stem: str) -> bool:
        return len(self.holds[stem]) <= max(3, min(RARE_LINES, len(self.lines) // 10))


def _shared(a: Line, b: Line) -> list[str]:
    return sorted(a.text.stems.keys() & b.text.stems.keys())


# --------------------------------------------------------------------------------------------------- repeated takes
def repeats(ix: Index) -> tuple[list[dict], set[tuple[int, int]]]:
    """Groups of the creator's lines that say nearly the same, and which one is the better take. Also every pair that was found."""
    mine = [p for p, x in enumerate(ix.lines) if x.creator and len(x.text.words) >= 3]
    said = {p: [w for w, _, _ in ix.lines[p].text.words] for p in mine}
    comp = {p: [W.stem(w) or w for w in ws] for p, ws in said.items()}
    last: dict[tuple, int] = {}
    pairs = set()
    for n, p in enumerate(mine):
        pairs |= {(q, p) for q in mine[max(0, n - 4):n] if ix.lines[q].source_id == ix.lines[p].source_id}
        for i in range(len(comp[p]) - 2):
            key = tuple(comp[p][i:i + 3])
            if last.get(key, p) != p:
                pairs.add((last[key], p))           # chained to the line before that has it, so a refrain stays cheap
            last[key] = p
    same, parent = set(), {p: p for p in mine}

    def root(p):
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p
    for a, b in sorted(pairs):
        x, y = comp[a], comp[b]
        short = min(len(x), len(y))
        if sum((Counter(x) & Counter(y)).values()) < SAME_TAKE * short:
            continue
        head_a, head_b = x[:len(y)], y[:len(x)]
        unfinished = len(x) < len(y) and ix.lines[a].text.end != "finished"      # a start that breaks off is compared with the start
        if len(x) < 0.6 * len(y) and not unfinished or len(y) < 0.6 * len(x):
            continue
        if SequenceMatcher(None, head_a if unfinished else x, head_b if unfinished else y, autojunk=False).ratio() >= SAME_TAKE:
            same.add((a, b))
            parent[root(b)] = root(a)
    groups = defaultdict(list)
    for p in mine:
        groups[root(p)].append(p)
    return [_judge(ix, g) for g in groups.values() if len(g) > 1], same


_NOISE = frozenset("um umm uh uhm erm hm hmm mhm eee".split())      # not "ovaj" and "znaci": they can be words of the sentence


def _spoken(x: Line) -> list[str]:
    """The exact words, with signs and units ("-5" is not "5"), without noises."""
    return [t.replace("\u2019", "'") for t in tokens(x.text.speech) if t not in _NOISE]


def _weighty(words: Iterable[str]) -> Counter:
    """The words that turn a sentence round or change its amount."""
    folded = map(W.fold, words)
    return Counter(w for w in folded if any(c.isdigit() for c in w) or w in W.NUMBER_WORDS or w in W.TURNS or W.negates(w))


def _part_of(short: list[str], long: list[str], breaks_off: bool) -> bool:
    """Does the longer line say all of the shorter one, in the same order, and add nothing that changes the meaning?"""
    if breaks_off and short:            # what comes after the point where it broke off cannot contradict it
        n = len(short) - 1
        if short[:n] == long[:n] and len(long) > n and long[n].startswith(short[n]):
            return True
    rest = iter(long)
    return all(w in rest for w in short) and _weighty(short) == _weighty(long)


def _judge(ix: Index, group: list[int]) -> dict:
    lines = [ix.lines[p] for p in group]
    pauses = {p: fillers(ix.lines[p].text.raw) for p in group}
    length = {p: len(ix.lines[p].text.words) - len(pauses[p]) for p in group}
    longest = max(length.values())

    def merits(p):
        x = ix.lines[p]
        return (x.text.end == "finished" or (x.text.end == "open" and not x.punctuated), length[p] >= 0.8 * longest, -len(pauses[p]))
    out = {"lines": [x.index for x in lines], "times": [[x.source_id, x.start_s, x.end_s] for x in lines], "words": [x.text.raw for x in lines],
           "better": None, "why": "", "confidence": 0.0, "question": None}
    # decided only when every line is a part of the next longer one: then nothing that was said differently is lost
    spoken = {p: _spoken(ix.lines[p]) for p in group}
    by_length = sorted(group, key=lambda p: len(spoken[p]))
    apart = [(a, b) for a, b in zip(by_length, by_length[1:]) if not _part_of(spoken[a], spoken[b], ix.lines[a].text.end == "broken" or (ix.lines[a].punctuated and ix.lines[a].text.end == "open"))]
    if any(_weighty(spoken[a]) != _weighty(spoken[b]) for a, b in apart):
        out["why"] = "the takes differ in a number, a negation or a word such as only, almost, more"
        out["question"] = "These lines say nearly the same but not with the same number, negation or amount: which one is right?"
        return out
    if apart:
        out["why"] = "the takes do not have the same words in the same order"
        out["question"] = "These lines are built alike but differ in words or in their order: two takes, or two different things?"
        return out
    if len({ix.lines[p].question is not None for p in group if ix.lines[p].text.end == "finished"}) > 1:
        out["why"] = "one asks what the other states"
        out["question"] = "The same words are once a question and once a statement: which one is meant?"
        return out
    top = max(map(merits, group))
    best = [p for p in group if merits(p) == top]
    if len({ix.lines[p].source_id for p in best}) > 1:
        out["why"] = "equally complete, in different recordings; which was filmed later is not known"
        out["question"] = "These takes are in different recordings and equally complete: which one should be used?"
        return out
    rest = [merits(p) for p in group if p not in best]
    why = []
    if any(not m[0] and top[0] for m in rest):
        why.append("it is a finished sentence and another is not")
    if any(not m[1] and top[1] for m in rest):
        why.append("it says more of the line")
    if any(m[:2] == top[:2] and m[2] < top[2] for m in rest):
        why.append("it has fewer filler words")
    if len(best) > 1:
        why.append("it is the later one of equal takes")
    out.update(better=ix.lines[best[-1]].index, why="; ".join(why), confidence=0.45 if len(best) == 1 and any(m[:2] != top[:2] for m in rest) else 0.35 if len(best) == 1 else 0.25)
    return out


# --------------------------------------------------------------------------------------------------- questions, announcements
def _ref(x: Line, words: str | None = None) -> dict:
    return {"line": x.index, "source_id": x.source_id, "start_s": x.start_s, "end_s": x.end_s, "speaker": x.speaker, "words": words or x.text.raw}


def questions(ix: Index, same: set[tuple[int, int]]) -> list[dict]:
    out = []
    for p, q in enumerate(ix.lines):
        if not q.question:
            continue
        own = ix.by_source[q.source_id]
        n = bisect.bisect_right(own, p)
        later = own[n:]
        near = later[:NEAR_LINES]
        rare = [s for s in q.text.stems if ix.rare(s)]
        far = {c for s in rare for c in ix.holds[s] if c > p and ix.lines[c].source_id == q.source_id}
        best = None
        for c in sorted(far.union(near)):
            x = ix.lines[c]
            if x.question and x.question.strip() == x.text.raw.strip() or (p, c) in same or not x.text.words:
                continue
            shared = _shared(q, x)
            reply = c == later[0] and None not in (q.speaker, x.speaker) and q.speaker != x.speaker
            reasons, points = [], 0
            if shared:
                points += min(2, len(shared)) + any(s in rare for s in shared) * (len(shared) > 1)
                reasons.append("same words: " + ", ".join(x.quote(x.text.stems[s] for s in shared[:4])))
            if c in near[:2] and (x.text.words[0][0] in W.ANSWER_OPENERS or x.text.words[1:2] and x.text.words[1][0] in W.CONFIRMS):
                points += 2
                reasons.append(f"opens like an answer: {x.quote([x.text.words[0][1:]])[0]}")
            if reply:
                points += 2
                reasons.append("another person speaks right after the question")
            if points and (best is None or points > best[0]):
                best = (points, x, reasons, later.index(c, 0, 50) if c in later[:50] else 50)
        row = {**_ref(q, q.question), "state": "answered", "answer": None, "why": "", "confidence": 0.0}
        if best and best[0] >= 2 or best and best[3] < NEAR_LINES:
            row.update(answer=_ref(best[1]), why="; ".join(best[2]), confidence=round(min(CAP - 0.05, 0.15 + 0.08 * best[0]), 2), lines_later=best[3] + 1)
        elif near:
            row.update(state="unclear", why="something is said after it, but no word shows that it is the answer")
        else:
            row.update(state="no_answer", why="nothing is said after it in this recording")
        out.append(row)
    return out


def promises(ix: Index, same: set[tuple[int, int]], shows: Sequence[bool]) -> list[dict]:
    """Things the creator announces. `shows[p]`: line p shows something, states a result or draws a conclusion."""
    out = []
    for p, x in enumerate(ix.lines):
        cue = x.text.find(W.PROMISE) if x.creator else None
        if not cue:
            continue
        things = W.promised(x.text)
        row = {**_ref(x, cue), "announced": x.quote(things.values()), "state": "unclear", "where": None, "why": "", "confidence": 0.0}
        out.append(row)
        if not things:
            row["why"] = "the line does not name what is announced"
            continue
        found = Counter(c for s in things for c in ix.holds[s] if (c > p or ix.lines[c].source_id != x.source_id) and (p, c) not in same and (c, p) not in same)

        def enough(c):                      # one word of two will do only where something is shown, in the same recording
            return found[c] >= min(2, len(things)) or (len(things) == 2 and shows[c] and ix.lines[c].source_id == x.source_id)
        # shown beats mentioned; then more of the words; then the earlier place
        hits = sorted((c for c in found if ix.lines[c].creator and ix.lines[c].text.find(W.PROMISE) is None),
                      key=lambda c: (not enough(c), not shows[c], ix.lines[c].source_id != x.source_id, -found[c], c))
        if hits and enough(hits[0]):
            c = ix.lines[hits[0]]
            told = c.quote(c.text.stems[s] for s in things if s in c.text.stems)
            row.update(state="shown" if shows[hits[0]] else "mentioned_again", where=_ref(c), confidence=round(min(0.45, 0.2 + 0.1 * found[hits[0]] + 0.05 * shows[hits[0]]), 2),
                       why=f"later: {', '.join(told)}" + ("" if c.source_id == x.source_id else " (in another recording; the order is not known)"))
        else:
            row.update(state="open", confidence=0.35 if not hits else 0.25, where=_ref(ix.lines[hits[0]]) if hits else None,
                       why="none of these words is said again by the creator" if not hits else "only a part of these words is said again")
    return out


def callbacks(ix: Index, same: set[tuple[int, int]]) -> list[dict]:
    """Two places far apart that share words said nowhere else (three lines at most)."""
    pairs = defaultdict(list)
    for s, ps in ix.holds.items():
        ps = [p for p in ps if ix.lines[p].creator] if 2 <= len(ps) <= 3 else []
        if len(ps) >= 2 and len(s) >= 4 and ix.lines[ps[0]].source_id == ix.lines[ps[-1]].source_id and ix.lines[ps[-1]].start_s - ix.lines[ps[0]].end_s >= CALLBACK_GAP_S:
            pairs[ps[0], ps[-1]].append(s)
    out = []
    for (a, b), shared in pairs.items():
        x, y = ix.lines[a], ix.lines[b]
        if (a, b) in same:
            continue
        cue = y.text.find(W.POINTS_BACK)
        out.append({"setup": _ref(x), "payoff": _ref(y), "shared_words": [[u, v] for u, v in zip(x.quote(x.text.stems[s] for s in sorted(shared)), y.quote(y.text.stems[s] for s in sorted(shared)))],
                    "points_back": cue, "gap_s": round(y.start_s - x.end_s, 1), "confidence": round(min(0.45, 0.1 + 0.1 * len(shared) + 0.15 * bool(cue)), 2)})
    out.sort(key=lambda r: (-r["confidence"], -r["gap_s"], r["setup"]["line"]))
    return out[:MAX_CALLBACKS]


# --------------------------------------------------------------------------------------------------- sections
def sections(ix: Index) -> tuple[list[dict], list[dict]]:
    """Where the words change, the topic probably does (the words of the lines before and after a place are compared)."""
    out, moves = [], []
    for source, ps in ix.by_source.items():
        cuts = _cuts([ix.lines[p] for p in ps], ix)
        edges = [0, *sorted(cuts), len(ps)]
        for n, (a, b) in enumerate(zip(edges, edges[1:])):
            part = [ix.lines[p] for p in ps[a:b]]
            count = Counter(s for x in part for s in x.text.stems)
            weight = {s: c * math.log(1 + len(ix.lines) / len(ix.holds[s])) for s, c in count.items() if c >= 2 or len(part) < MIN_SECTION}
            top = sorted(weight, key=lambda s: (-weight[s], s))[:4]
            names = [next(x.quote([x.text.stems[s]])[0] for x in part if s in x.text.stems) for s in top]
            out.append({"section": len(out) + 1, "source_id": source, "start_s": part[0].start_s, "end_s": max(x.end_s for x in part), "first_line": part[0].index, "last_line": part[-1].index,
                        "lines": len(part), "frequent_words": names, "confidence": round(min(0.45, cuts[a]["depth"] * 0.5), 2) if a else None})
            if a:
                cut, before, after = cuts[a], ix.lines[ps[a - 1]], part[0]
                kind = "spoken" if cut["cue"] else "pause" if cut["pause"] else "abrupt"
                moves.append({"from_section": len(out) - 1, "to_section": len(out), "after": _ref(before), "before": _ref(after, cut["cue"] or None), "kind": kind,
                              "note": {"spoken": "the change is said in words", "pause": f"no words announce it, but there are {cut['pause'] or 0:.1f} s of quiet",
                                       "abrupt": "neither words nor a pause announce it: a title or a picture may help"}[kind]})
    return out, moves


def _cuts(lines: list[Line], ix: Index) -> dict[int, dict]:
    n = len(lines)
    if n < 2 * MIN_SECTION:
        return {}
    limit = max(2, n // 2)
    use = [[s for s in x.text.stems if 2 <= len(ix.holds[s]) <= limit] for x in lines]
    alike = [1.0] * n                       # alike[i]: the words before line i against those from line i on
    for i in range(1, n):
        a = Counter(s for u in use[max(0, i - BLOCK):i] for s in u)
        b = Counter(s for u in use[i:i + BLOCK] for s in u)
        if a and b:
            alike[i] = sum(a[s] * b[s] for s in a) / math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    found = {}
    for i in range(MIN_SECTION, n - MIN_SECTION + 1):
        near = alike[max(1, i - 2 * BLOCK):i + 2 * BLOCK + 1]
        m = min(i - 1, 2 * BLOCK)
        depth = (max(near[:m + 1]) - alike[i]) + (max(near[m:]) - alike[i])
        cue = lines[i].text.find(_TRANSITION_START)
        pause = lines[i].before_s if (lines[i].before_s or 0) >= LONG_PAUSE_S else None
        found[i] = {"depth": depth, "cue": cue, "pause": pause, "total": depth + 0.3 * bool(cue) + 0.1 * bool(pause)}
    total = [f["total"] for f in found.values()]
    need = max(0.5, statistics.fmean(total) + 0.5 * statistics.pstdev(total))
    taken: dict[int, dict] = {}
    blocked = bytearray(n + 1)
    for i in sorted(found, key=lambda i: (-found[i]["total"], i)):
        if found[i]["total"] >= need and found[i]["depth"] > 0.15 and not blocked[i]:
            taken[i] = found[i]
            for j in range(max(0, i - MIN_SECTION + 1), min(n, i + MIN_SECTION)):
                blocked[j] = 1
    return taken


_TRANSITION_START = W.re.compile(r"\A" + W.TRANSITION.pattern)


# --------------------------------------------------------------------------------------------------- pace, pictures
def pacing(ix: Index) -> dict:
    """Words per second of the creator's lines against the creator's own median, and long stretches without a break."""
    speed = {}
    for x in ix.lines:
        seconds = x.end_s - x.start_s - sum(b - a for a, b in x.inner_quiet)
        if x.creator and len(x.text.words) >= 4 and seconds >= 1.0:
            speed[x.index] = (x, len(x.text.words) / seconds)
    middle = statistics.median(v for _, v in speed.values()) if len(speed) >= 5 else None
    odd = [{**_ref(x), "words_per_s": round(v, 2), "pace": "fast" if v > middle else "slow", "against_median": round(v / middle, 2)}
           for x, v in speed.values() if v >= FAST * middle or v <= SLOW * middle] if middle else []
    runs, run = [], None

    def close():
        if run and run["end_s"] - run["start_s"] >= LONG_STRETCH_S:
            runs.append(run)
    for x in ix.lines:
        if not x.creator:
            close()
            run = None
            continue
        inner = [q for q in x.inner_quiet if q[1] - q[0] >= BREAK_S]
        if run and run["source_id"] == x.source_id and (x.before_s or 0) < BREAK_S:
            run["last_line"] = x.index
            run["end_s"] = inner[0][0] if inner else max(run["end_s"], x.end_s)
        else:
            close()
            run = {"source_id": x.source_id, "start_s": x.start_s, "end_s": inner[0][0] if inner else x.end_s, "first_line": x.index, "last_line": x.index}
        if inner:
            close()
            run = {"source_id": x.source_id, "start_s": inner[-1][1], "end_s": x.end_s, "first_line": x.index, "last_line": x.index}
    close()
    return {"median_words_per_s": None if middle is None else round(middle, 2), "measured_lines": len(speed), "unusual": odd,
            "long_stretches": [{**r, "seconds": round(r["end_s"] - r["start_s"], 1)} for r in runs]}


def pictures(ix: Index) -> list[dict]:
    """Lines that name something a viewer could be shown. One row per line, with every reason."""
    out = []
    for x in ix.lines:
        if not x.creator:
            continue
        why = []
        for what, pattern in (("number", W.NUMBER), ("process", W.STEP), ("thing", W.NAMED), ("thing", W.POINTED)):
            if words := x.text.find(pattern):
                why.append({"names": what, "words": words})
        if (name := _name(x)) and not any(name in y["words"] for y in why):
            why.append({"names": "name", "words": name})
        if why:
            out.append({**_ref(x), "why": why, "confidence": round(min(0.4, 0.15 + 0.1 * len(why)), 2)})
    return out


def _name(x: Line) -> str | None:
    """A capital letter inside a sentence. Says nothing in text that is all capitals or has none."""
    raw = x.text.raw
    if raw.isupper():
        return None
    for (_, _, end), (word, a, b) in zip(x.text.words, x.text.words[1:]):
        if raw[a].isupper() and b - a > 1 and not word.startswith("i'") and not W.re.search(r"[.!?\u2026:\"\u201c\u201e\u201d]", raw[end:a]):
            return raw[a:b]
    return None
