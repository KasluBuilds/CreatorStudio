"""What lies on top of the spoken edit: section labels, pictures, music, captions, and the needs for missing pictures.

All positions here are timeline frames. Protected zones (jokes, reactions, reveals, demonstrations with the beat around
them, and the cold open) are never covered by a picture or a label.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import accumulate
from typing import Sequence

from creative_director.analysis import terms
from edit_plan.frames import FrameRate, timeline_duration, to_rate
from edit_plan.schema import Caption, Rationale, Segment, TranscriptRange

from .inputs import PICTURE_KINDS, Asset, Entry
from .model import AssetNeed, EditorConfig, Log
from .text import chunk_words, match_keywords

# Working labels the Creative Director generates ("Part 2: humor or reaction"); no viewer should read them.
_WORKING_LABEL = re.compile(r"^(?:Part \d+(?:: .*)?|Teaser|Opening question|Lead-in)$", re.I)
MAX_LABEL_CHARS = 60


@dataclass(frozen=True)
class Placed:
    """One transcript entry on the timeline. `offset` maps a source frame to the timeline (see `at`)."""
    source_id: str
    entry: Entry
    section_id: str
    start: int
    end: int
    piece_start: int                # timeline frame of the V1 piece that holds the entry ...
    piece_in: int                   # ... and its first source frame
    src_rate: FrameRate
    tl_rate: FrameRate
    protected: str | None           # why nothing may cover it
    explains: bool = False          # the brief marks it as an explanation

    def at(self, source_frame: int) -> int:
        n = max(0, source_frame - self.piece_in)
        return min(max(self.piece_start + timeline_duration(n, self.src_rate, self.tl_rate), self.start), self.end)


@dataclass(frozen=True)
class SectionSpan:
    section_id: str
    title: str
    start: int
    end: int
    is_opener: bool


def frames_of(seconds: float, rate: FrameRate) -> int:
    return round(Fraction(repr(seconds)) * rate.value)


def protected_zones(placed: Sequence[Placed], total: int) -> list[tuple[int, int]]:
    """Protected entries together with the pauses on both sides (the beat belongs to the moment)."""
    out = []
    for i, p in enumerate(placed):
        if p.protected:
            out.append((placed[i - 1].end if i else 0, placed[i + 1].start if i + 1 < len(placed) else total))
    return out


def _hits(zones: Sequence[tuple[int, int]], a: int, b: int) -> bool:
    return any(x < b and a < y for x, y in zones)


# ----------------------------------------------------------------------------- section labels

def place_labels(sections: Sequence[SectionSpan], zones, tl: FrameRate, cfg: EditorConfig, track: str,
                 log: Log) -> list[Segment]:
    if not cfg.titles:
        return []
    n = frames_of(cfg.title_s, tl)
    spacing = frames_of(cfg.title_spacing_s, tl)
    out: list[Segment] = []
    body = [s for s in sections if not s.is_opener]
    for s in body:
        text = " ".join(s.title.split())
        why = None
        if _WORKING_LABEL.match(text):
            why = "the brief's title is an internal working label, not something a viewer should read; give the section a " \
                  "real title in the brief to show it"
        elif not text or len(text) > MAX_LABEL_CHARS:
            why = f"a label needs 1 to {MAX_LABEL_CHARS} characters"
        elif len(body) < 2:
            why = "a video with one section needs no section label"
        elif len(out) >= cfg.max_titles or (out and s.start - out[-1].record_in < spacing):
            why = "labels stay sparse: another one is too close or the limit is reached"
        elif s.end - s.start < 2 * n:
            why = "the section is too short to carry a label"
        elif _hits(zones, s.start, s.start + n):
            why = "it would cover a protected moment"
        where = dict(record_in=s.start, record_out=min(s.start + n, s.end), brief_item_id=s.section_id)
        if why:
            log.add("title", "skipped", why, ("section marker is kept",), 0.9, **where)
            continue
        out.append(Segment(f"title{len(out) + 1}", "title", track, s.start,
                           Rationale("section label from the brief's section title (editorial text, not speech)", s.section_id),
                           title_text=text, title_duration_frames=n, title_position="upper_third"))
        log.add("title", "placed", "label at the start of a section, taken from the brief", (f"{cfg.title_s:g} s",), 0.7, **where)
    return out


# ----------------------------------------------------------------------------- pictures

@dataclass(frozen=True)
class _Slot:
    start: int
    room: int           # timeline frames available from `start` for at most one picture
    placed: Placed


def _slot(p: Placed, first_word: int | None, sections, zones, tl, cfg) -> _Slot:
    start = p.at(p.entry.words[first_word][0]) if first_word is not None and p.entry.words \
        and first_word < len(p.entry.words) else p.start
    start = min(start, p.end - 1)               # a word without length at the end of a line still belongs to it
    limit = next(s.end for s in sections if s.start <= start < s.end)
    limit = min([limit] + [a for a, _ in zones if a >= start])
    shortest, longest = frames_of(cfg.broll_min_s, tl), frames_of(cfg.broll_max_s, tl)
    want = max(p.end - start, shortest)         # stay with the words it illustrates
    return _Slot(start, 0 if _hits(zones, start, start + 1) else min(limit - start, want, longest), p)


def visual_needs(placed: Sequence[Placed], sections, zones, tl: FrameRate, cfg: EditorConfig) -> list[AssetNeed]:
    """Where a picture would help: explanations, and long stretches without any visual change. Independent of the
    supplied assets, so the ids are the same before and after assets are delivered."""
    counts = Counter(t for p in placed for t in terms(p.entry.text))
    every, shortest = frames_of(cfg.visual_need_every_s, tl), frames_of(cfg.broll_min_s, tl)
    out: list[AssetNeed] = []
    last_change = 0
    for p in placed:
        due = p.start - last_change >= every
        if p.protected or not (due or p.explains) or len(out) >= cfg.max_visual_needs:
            continue
        words = tuple(sorted(terms(p.entry.text), key=lambda t: (-counts[t], t))[:5])
        slot = _slot(p, None, sections, zones, tl, cfg)
        if not words or slot.room < shortest:
            continue
        kind = "diagram" if p.explains else "b_roll"
        key = hashlib.sha256(f"{kind}|{p.source_id}|{p.entry.start}|{p.entry.end}".encode()).hexdigest()[:12]
        if any(n.need_id == f"need-{key}" for n in out):
            continue
        why = "an explanation" if p.explains else "a long stretch without a visual change"
        out.append(AssetNeed(f"need-{key}", kind, f"supporting picture for {why}; topic words: {', '.join(words)}", words,
                             slot.start, slot.room, p.section_id))
        last_change = slot.start + slot.room
    return out


def place_pictures(assets: Sequence[Asset], placed: Sequence[Placed], sections, zones, needs: Sequence[AssetNeed],
                   tl: FrameRate, cfg: EditorConfig, backend: str, track: str,
                   log: Log) -> tuple[list[Segment], list[tuple[int, int]]]:
    """The segments and the timeline ranges they cover."""
    by_need = {n.need_id: next(p for p in placed if p.start == n.record_in) for n in needs}
    shortest, spacing = frames_of(cfg.broll_min_s, tl), frames_of(cfg.broll_spacing_s, tl)
    out: list[Segment] = []
    taken: list[tuple[int, int]] = []
    for a in sorted(assets, key=lambda a: (a.need_id not in by_need, a.asset_id)):
        if a.kind not in PICTURE_KINDS:
            continue
        if a.source.is_still and backend == "resolve":
            log.add("asset", "skipped", f"{a.asset_id}: still images are not supported by the Resolve backend", (), 1.0)
            continue
        options: list[tuple[Placed, int | None, str, float]] = []
        if a.need_id in by_need:
            options.append((by_need[a.need_id], None, f"delivered for {a.need_id}", 0.7))
        ranked = []
        for p in placed:
            exact, inflected, first = match_keywords(a.keywords, p.entry.text)
            if exact + inflected:
                ranked.append((-exact, -inflected, p.start, first, p))
        for e, f, _, first, p in sorted(ranked, key=lambda r: r[:3]):
            options.append((p, first, f"{-e} keyword(s) match exactly, {-f} in another word form", 0.65 if e else 0.45))
        problem = "none of its keywords occur in the kept speech" if not options else None
        for p, first, evidence, confidence in options:
            slot = _slot(p, first, sections, zones, tl, cfg)
            rate = to_rate(a.source.frame_rate)
            n_src = min(a.source.duration_frames, int(slot.room * rate.value / tl.value))
            n = timeline_duration(n_src, rate, tl)
            if p.protected or slot.room == 0:
                problem = f"it would cover a protected moment ({p.protected or 'the beat around it'})"
            elif n < shortest:
                problem = f"less than {cfg.broll_min_s:g} s would be visible"
            elif _hits(taken, slot.start - spacing, slot.start + n + spacing):
                problem = "another picture is too close"
            else:
                taken.append((slot.start, slot.start + n))
                out.append(Segment(f"broll{len(out) + 1}", "b_roll", track, slot.start,
                                   Rationale(f"{a.kind} over dialogue ({evidence}); the creator's sound continues", p.section_id),
                                   source_id=a.source.source_id, source_in=0, source_out=n_src,
                                   range_convention="exclusive_out", media="video"))
                log.add("asset", "placed", f"{a.asset_id}: {a.kind} supports what is said here",
                        (evidence, f"rights: {a.source.rights}"), confidence, source_id=p.source_id,
                        source_in=p.entry.start, source_out=p.entry.end, record_in=slot.start, record_out=slot.start + n,
                        brief_item_id=p.section_id)
                problem = None
                break
        if problem:
            log.add("asset", "skipped", f"{a.asset_id}: {problem}", (), 0.9)
    return sorted(out, key=lambda s: s.record_in), taken


def open_needs(needs: Sequence[AssetNeed], pictures: Sequence[tuple[int, int]], tl: FrameRate,
               cfg: EditorConfig) -> tuple[AssetNeed, ...]:
    spacing = frames_of(cfg.broll_spacing_s, tl)
    return tuple(n for n in needs if not _hits(pictures, n.record_in - spacing, n.record_in + n.duration_frames + spacing))


# ----------------------------------------------------------------------------- music

def place_music(assets: Sequence[Asset], total: int, tl: FrameRate, cfg: EditorConfig, backend: str, track: str,
                item: str, log: Log) -> list[Segment]:
    out: list[Segment] = []
    for a in assets:
        if a.kind != "music":
            continue
        why = None
        if backend == "resolve":
            why = "the Resolve backend cannot set a clip's volume, and music at full level would cover the speech"
        elif not cfg.music:
            why = "music is switched off"
        elif out:
            why = "one piece of music is enough; there is no rule here for choosing between several"
        if why is None:
            rate = to_rate(a.source.frame_rate)
            n_src = min(a.source.duration_frames, int(total * rate.value / tl.value))
            n = timeline_duration(n_src, rate, tl)
            if n < 1:
                why = "it is shorter than one timeline frame"
        if why:
            log.add("asset", "skipped", f"{a.asset_id}: {why}", (), 1.0)
            continue
        out.append(Segment("music1", "music", track, 0, Rationale("cleared music, low under the speech", item),
                           source_id=a.source.source_id, source_in=0, source_out=n_src, range_convention="exclusive_out",
                           media="audio", audio_gain_db=cfg.music_gain_db))
        log.add("asset", "placed", f"{a.asset_id}: music from the start at a fixed {cfg.music_gain_db} dB, played once, no "
                "loop and no fade", (f"rights: {a.source.rights}", "its loudness was not measured"), 0.5,
                record_in=0, record_out=n, brief_item_id=item)
    return out


# ----------------------------------------------------------------------------- captions

LEAST_S = 0.6                   # below this a caption is a flash
JOIN_S = 0.3                    # lines this close may share a caption
LAG_S = 0.25                    # how late the next caption may be to avoid one

def place_captions(placed: Sequence[Placed], cfg: EditorConfig, track: str, log: Log) -> list[Caption]:
    """Verbatim captions. Word times are used when the transcript has them; otherwise they are shared out by length."""
    out: list[Caption] = []
    busy = 0
    for p, lines in _joined(placed, cfg):
        e = p.entry
        named = tuple(f"transcript entry {x.index}" for x in lines)
        last_word = list(accumulate(len(x.text.split()) for x in lines))     # words up to the end of each line
        if not e.text.strip():
            continue
        times = e.words
        where = dict(source_id=p.source_id, source_in=e.start, source_out=e.end, record_in=p.start, record_out=p.end,
                     brief_item_id=p.section_id)
        longest = frames_of(cfg.caption_max_s, p.src_rate)
        chunks = chunk_words(e.text, times or _estimated_times(e), cfg.caption_max_chars, longest,
                             _wanted(cfg, p.src_rate))
        if any(x.words is None for x in lines) and len(chunks) > 1:
            log.add("caption_timing", "estimated", "caption times inside this line are shared out by text length because the "
                    "transcript has no usable word times", named, 0.5, **where)
        starts = [p.at(a) for _, a, _ in chunks]
        starts[0] = max(starts[0], busy)
        ends = starts[1:] + [p.end]
        if any(b <= a for a, b in zip(starts, ends)):
            if p.end <= starts[0]:
                log.add("caption_timing", "skipped", "no caption: the line has no free time on the caption track",
                        named, 0.9, **where)
                continue
            chunks, starts, ends = [(e.text.strip(), e.start, e.end)], starts[:1], [p.end]
            log.add("caption_timing", "estimated", "the line is too short to split; shown as one caption that may exceed the "
                    "line length", named, 0.5, **where)
        done = 0
        for (text, _, _), a, b in zip(chunks, starts, ends):
            first, done = done, done + len(text.split())
            quoted = [x for x, upto in zip(lines, last_word) if first < upto and upto - len(x.text.split()) < done]
            b = min(b, a + frames_of(cfg.caption_max_s, p.tl_rate))
            out.append(Caption(f"cap{len(out) + 1}", text, track, a, b - a,
                               Rationale(f"verbatim quote of transcript entry {' and '.join(str(x.index) for x in quoted)} "
                                         f"of {p.source_id}", p.section_id),
                               TranscriptRange(p.source_id, quoted[0].start, quoted[-1].end)))
            busy = b
    return _lengthen(out, placed[-1].end, cfg, placed[-1].tl_rate) if out else out


def _wanted(cfg: EditorConfig, rate) -> int:
    return frames_of(min(cfg.caption_min_s, cfg.caption_max_s), rate)


def _joined(placed: Sequence[Placed], cfg: EditorConfig) -> list[tuple[Placed, list[Entry]]]:
    """A line too short to read alone is split into captions together with a neighbour that follows at once in the same
    recording and piece. Each item comes with the transcript lines it is made of."""
    out: list[tuple[Placed, list[Entry]]] = []
    least = None
    for p in placed:
        q, lines = out[-1] if out else (None, [])
        length = p.entry.end - p.entry.start
        if q is not None and (q.source_id, q.piece_start, q.piece_in, q.section_id, q.entry.speaker) == (
                p.source_id, p.piece_start, p.piece_in, p.section_id, p.entry.speaker) \
                and q.entry.text.strip() and p.entry.text.strip():
            a, b = q.entry, p.entry
            possible = all(x.end - x.start >= len(x.text.split()) for x in (a, b))     # broken times: leave the line alone
            if possible and min(least, length) < _wanted(cfg, p.src_rate) and 0 <= b.start - a.end <= frames_of(JOIN_S, p.src_rate):
                words = tuple(a.words or _estimated_times(a)) + tuple(b.words or _estimated_times(b))
                out[-1] = (replace(q, end=p.end, entry=replace(a, end=b.end, words=words,
                                                               text=a.text.strip() + " " + b.text.strip())), [*lines, b])
                least = length
                continue
        out.append((p, [p.entry]))
        least = length
    return out


def _lengthen(captions: list[Caption], end: int, cfg: EditorConfig, rate) -> list[Caption]:
    """A caption that is too short to read stays into the pause after its line. Where another caption follows at once, that one
    starts a little later (at most LAG_S), as long as it keeps LEAST_S itself and belongs to the same section."""
    want, lag = _wanted(cfg, rate), frames_of(LAG_S, rate)
    for k in range(len(captions) - 1, -1, -1):              # from the end: a follower first takes the room after itself
        c = captions[k]
        after = captions[k + 1] if k + 1 < len(captions) else None
        room = after.record_in if after else end
        same = after is not None and after.rationale.brief_item_id == c.rationale.brief_item_id
        stop = min(c.record_in + want, room)
        missing = min(c.record_in + frames_of(LEAST_S, rate), end) - max(stop, c.record_in + c.duration_frames)
        give = min(missing, lag, after.duration_frames - frames_of(LEAST_S, rate)) if same and stop == room else 0
        if give > 0:
            stop = room + give
            captions[k + 1] = replace(after, record_in=stop, duration_frames=after.duration_frames - (stop - room))
        if stop > c.record_in + c.duration_frames:
            captions[k] = replace(c, duration_frames=stop - c.record_in)
    return captions


def _estimated_times(e: Entry) -> list[tuple[int, int]]:
    spans = [m.span() for m in re.finditer(r"\S+", e.text)]
    first, size, length = spans[0][0], spans[-1][1] - spans[0][0], e.end - e.start
    return [(e.start + (a - first) * length // size, e.start + (b - first) * length // size) for a, b in spans]
