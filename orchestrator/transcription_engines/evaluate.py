"""Measure a transcript against a known-correct reference (TRANSCRIPTION_ENGINE_BRIEF.md section 6). Pure functions.

Words are compared without case and punctuation, but WITH diacritics: "sto" for "što" is an error. Numbers written as
digits ("60" for "sixty") count as errors too; the listed substitutions show them. Only a person can say which errors
matter, so every count comes with the words behind it.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Sequence

from .errors import EngineError

# Sounds of hesitation, plus Croatian words that are often used as one. The latter are also ordinary words.
DEFAULT_FILLERS = ("um", "uh", "er", "erm", "hm", "hmm", "mhm", "ah", "eh", "ovaj", "znači", "pa")
MAX_CELLS = 40_000_000            # about 6300 x 6300 words; the protocol uses 3-5 minutes
_TOKEN_RE = re.compile(r"\w+(?:['’]\w+)*")


def tokenise(text: str) -> list[str]:
    return [t.replace("’", "'") for t in _TOKEN_RE.findall(unicodedata.normalize("NFC", text).lower())]


def strip_diacritics(word: str) -> str:
    decomposed = unicodedata.normalize("NFD", word.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def align(ref: Sequence[str], hyp: Sequence[str]) -> list[tuple[int | None, int | None]]:
    """Cheapest word alignment: (i, j) match or substitution, (i, None) dropped, (None, j) added."""
    n, m = len(ref), len(hyp)
    if n * m > MAX_CELLS:
        raise EngineError("SAMPLE_TOO_LONG", f"{n} x {m} words are too many to align; measure a shorter sample")
    # One edit costs the same whatever its kind (the usual word error rate). Among equally short alignments the one
    # with more matching words is taken, by making a substitution dearer by less than any whole edit can add up to.
    edit = n + m + 1
    previous, back = [j * edit for j in range(m + 1)], [bytearray([2]) * (m + 1)]    # 0 diagonal, 1 dropped, 2 added
    for i in range(1, n + 1):
        row, moves, word = [i * edit], bytearray(m + 1), ref[i - 1]
        moves[0] = 1
        for j in range(1, m + 1):
            best, move = previous[j - 1] + (0 if word == hyp[j - 1] else edit + 1), 0
            if previous[j] + edit < best:
                best, move = previous[j] + edit, 1
            if row[j - 1] + edit < best:
                best, move = row[j - 1] + edit, 2
            row.append(best)
            moves[j] = move
        previous = row
        back.append(moves)
    pairs, i, j = [], n, m
    while i or j:
        move = back[i][j]
        i, j = i - (move != 2), j - (move != 1)
        pairs.append((None if move == 2 else i, None if move == 1 else j))
    return pairs[::-1]


@dataclass(frozen=True)
class Drift:
    """Hypothesis time minus reference time, in seconds; positive = the engine is late."""
    count: int
    median_s: float | None
    mean_abs_s: float | None
    max_abs_s: float | None

    @classmethod
    def of(cls, values: Sequence[float]) -> "Drift":
        if not values:
            return cls(0, None, None, None)
        return cls(len(values), round(statistics.median(values), 3), round(statistics.fmean(map(abs, values)), 3),
                   round(max(map(abs, values)), 3))


@dataclass(frozen=True)
class Evaluation:
    name: str
    reference_words: int
    hypothesis_words: int
    word_error_rate: float
    substituted: tuple[tuple[str, str], ...]          # (spoken, written)
    dropped: tuple[str, ...]
    added: tuple[str, ...]
    fillers_spoken: int
    fillers_lost: tuple[str, ...]
    repetitions_spoken: int
    repetitions_lost: tuple[str, ...]
    diacritic_words_spoken: int
    diacritics_lost: tuple[tuple[str, str], ...]      # right letters, wrong or missing diacritics
    reference_silence_s: float
    invented_in_silence: tuple[dict, ...]
    start_drift: Drift
    end_drift: Drift
    drift_first_third: Drift                          # start drift early and late in the recording:
    drift_last_third: Drift                           # a growing difference means the clock runs away
    audio_s: float | None = None
    runtime_s: float | None = None
    real_time_factor: float | None = None             # runtime / audio length; below 1 is faster than real time
    peak_memory_mb: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _repeats(words: Sequence[str]) -> list[tuple[int, int]]:
    """(start, unit length) of every immediate repetition of 1 to 3 words ("I I", "to je to je")."""
    out, i = [], 0
    while i < len(words):
        unit = next((n for n in (1, 2, 3) if i + 2 * n <= len(words) and words[i:i + n] == words[i + n:i + 2 * n]), None)
        if unit:
            out.append((i, unit))
            i += unit
        else:
            i += 1
    return out


def _flatten(segments) -> tuple[list[str], list[int]]:
    words, owner = [], []
    for k, s in enumerate(segments):
        found = tokenise(s.text)
        words += found
        owner += [k] * len(found)
    return words, owner


def _silences(segments, minimum_s: float, audio_s: float | None) -> list[tuple[float, float]]:
    out, reached = [], 0.0
    for s in sorted(segments, key=lambda x: x.start_s):
        if s.start_s - reached >= minimum_s:
            out.append((reached, s.start_s))
        reached = max(reached, s.end_s)
    if audio_s is not None and audio_s - reached >= minimum_s:
        out.append((reached, audio_s))
    return out


def _share_in_silence(s, silences) -> float:
    if s.end_s - s.start_s < 0.02:
        return float(any(a <= s.start_s <= b for a, b in silences))
    inside = sum(max(0.0, min(b, s.end_s) - max(a, s.start_s)) for a, b in silences)
    return inside / (s.end_s - s.start_s)


def evaluate(reference, hypothesis, *, name: str = "engine", audio_s: float | None = None,
             runtime_s: float | None = None, peak_memory_bytes: int | None = None,
             fillers: Sequence[str] = DEFAULT_FILLERS, min_silence_s: float = 1.0) -> Evaluation:
    """Compare two sequences of segments (`start_s`, `end_s`, `text`), or two Transcripts.

    `reference` must be what was really said and when: a script of synthetic speech, or a transcript corrected by a
    person. Text counts as invented when at least 80 % of its segment lies in reference silence and fewer than
    half of its words match spoken ones. (Such words may appear among the substitutions, as in any word error rate.)"""
    ref_segments = tuple(getattr(reference, "segments", reference))
    hyp_segments = tuple(getattr(hypothesis, "segments", hypothesis))
    ref, ref_owner = _flatten(ref_segments)
    hyp, hyp_owner = _flatten(hyp_segments)
    if not ref:
        raise EngineError("EMPTY_REFERENCE", "the reference contains no words")
    if audio_s is not None and audio_s <= 0:
        raise EngineError("BAD_SETTING", "audio_s must be positive")
    pairs = align(ref, hyp)
    matched = {i: j for i, j in pairs if i is not None and j is not None and ref[i] == hyp[j]}
    substituted = tuple((ref[i], hyp[j]) for i, j in pairs if i is not None and j is not None and ref[i] != hyp[j])
    dropped = tuple(ref[i] for i, j in pairs if j is None)
    added = tuple(hyp[j] for i, j in pairs if i is None)

    filler_set = {f.lower() for f in fillers}
    filler_at = [i for i, w in enumerate(ref) if w in filler_set]
    repeats = _repeats(ref)
    silences = _silences(ref_segments, min_silence_s, audio_s)
    right_words = Counter(hyp_owner[j] for j in matched.values())
    invented = tuple({"start_s": s.start_s, "end_s": s.end_s, "text": s.text} for k, s in enumerate(hyp_segments)
                     if 2 * right_words[k] < len(tokenise(s.text)) and _share_in_silence(s, silences) >= 0.8)

    # Times exist per segment only, so drift is read where a spoken segment and a written one begin (or end) on the
    # same word; anything else would compare two different moments.
    def edges(owner, last):
        return {k: i for i, k in (enumerate(owner) if last else reversed(list(enumerate(owner))))}
    starts, ends = [], []
    for out, last in ((starts, False), (ends, True)):
        hyp_edge = {i: k for k, i in edges(hyp_owner, last).items()}
        for k, i in sorted(edges(ref_owner, last).items()):
            if matched.get(i) in hyp_edge:
                r, h = ref_segments[k], hyp_segments[hyp_edge[matched[i]]]
                out.append((r.start_s, (h.end_s - r.end_s) if last else (h.start_s - r.start_s)))
    length = audio_s or max(s.end_s for s in ref_segments)
    return Evaluation(
        name=name, reference_words=len(ref), hypothesis_words=len(hyp),
        word_error_rate=round((len(substituted) + len(dropped) + len(added)) / len(ref), 4),
        substituted=substituted, dropped=dropped, added=added,
        fillers_spoken=len(filler_at), fillers_lost=tuple(ref[i] for i in filler_at if i not in matched),
        repetitions_spoken=len(repeats),
        repetitions_lost=tuple(" ".join(ref[i:i + 2 * n]) for i, n in repeats
                               if any(k not in matched for k in range(i, i + 2 * n))),
        diacritic_words_spoken=sum(strip_diacritics(w) != w for w in ref),
        diacritics_lost=tuple((r, h) for r, h in substituted if strip_diacritics(r) == strip_diacritics(h)),
        reference_silence_s=round(sum(b - a for a, b in silences), 3), invented_in_silence=invented,
        start_drift=Drift.of([d for _, d in starts]), end_drift=Drift.of([d for _, d in ends]),
        drift_first_third=Drift.of([d for t, d in starts if t < length / 3]),
        drift_last_third=Drift.of([d for t, d in starts if t >= 2 * length / 3]),
        audio_s=audio_s, runtime_s=runtime_s,
        real_time_factor=round(runtime_s / audio_s, 4) if runtime_s is not None and audio_s else None,
        peak_memory_mb=round(peak_memory_bytes / 2**20, 1) if peak_memory_bytes else None)


def format_table(results: Sequence[Evaluation]) -> str:
    """One column per engine, then the words behind the counts."""
    def num(v, digits=2, unit=""):
        return "-" if v is None else f"{v:.{digits}f}{unit}"
    rows = [("", [r.name for r in results])]
    for label, f in (
            ("words spoken / written", lambda r: f"{r.reference_words} / {r.hypothesis_words}"),
            ("word error rate", lambda r: num(r.word_error_rate * 100, 1, " %")),
            ("substituted", lambda r: str(len(r.substituted))),
            ("dropped", lambda r: str(len(r.dropped))),
            ("added", lambda r: str(len(r.added))),
            ("fillers lost", lambda r: f"{len(r.fillers_lost)} of {r.fillers_spoken}"),
            ("repetitions lost", lambda r: f"{len(r.repetitions_lost)} of {r.repetitions_spoken}"),
            ("diacritics lost", lambda r: f"{len(r.diacritics_lost)} of {r.diacritic_words_spoken}"),
            ("invented in silence", lambda r: f"{len(r.invented_in_silence)} in {r.reference_silence_s:.0f} s"),
            ("start drift median / max", lambda r: f"{num(r.start_drift.median_s)} / {num(r.start_drift.max_abs_s)} s"),
            ("end drift median / max", lambda r: f"{num(r.end_drift.median_s)} / {num(r.end_drift.max_abs_s)} s"),
            ("start drift first / last third", lambda r: f"{num(r.drift_first_third.median_s)} / "
                                                         f"{num(r.drift_last_third.median_s)} s"),
            ("runtime", lambda r: num(r.runtime_s, 1, " s")),
            ("real-time factor", lambda r: num(r.real_time_factor, 3)),
            ("peak memory", lambda r: num(r.peak_memory_mb, 0, " MB"))):
        rows.append((label, [f(r) for r in results]))
    first = max(len(r[0]) for r in rows)
    widths = [max(len(r[1][k]) for r in rows) for k in range(len(results))]
    lines = ["  ".join([label.ljust(first)] + [c.rjust(w) for c, w in zip(cells, widths)]).rstrip()
             for label, cells in rows]
    for r in results:
        lines += ["", f"{r.name}:"]
        for label, words in (("substituted", [f"{a} -> {b}" for a, b in r.substituted]), ("dropped", r.dropped),
                             ("added", r.added), ("repetitions lost", r.repetitions_lost),
                             ("invented in silence", [f"{d['start_s']:.1f} s {d['text']!r}" for d in r.invented_in_silence])):
            if words:
                shown = [w if n == 1 else f"{w} (x{n})" for w, n in Counter(words).most_common(25)]
                more = len(set(words)) - len(shown)
                lines.append(f"  {label}: {', '.join(shown)}" + (f" and {more} more" if more else ""))
    return "\n".join(lines)
