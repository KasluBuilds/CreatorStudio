"""`derive_shorts`: story brief + inventory + transcript -> independent vertical edit plans, and every refusal.

One plan per short. The variants for the platforms share it, because the picture is the same; they differ in file name
and in what was checked. A plan that does not pass `edit_plan.validate_plan` for the requested backend is never returned.
"""
from __future__ import annotations

import math
import re
from fractions import Fraction
from typing import Any, Mapping, Sequence

from creative_director import Material
from creative_director.safety import validate_brief_dict
from creative_director.schema import to_plain
from edit_plan import (SCHEMA_VERSION, Caption, EditPlan, ExportTarget, Marker, PlanMeta, QCExpectation, Rationale,
                       Segment, SourceEntry, TimelineSettings, Track, TranscriptRange, validate_plan)
from edit_plan.capability import TITLE_CENTERS, caption_center, caption_size
from edit_plan.frames import TimebaseError
from edit_plan.planner import brief_hash

from . import captions, framing, selection
from .framing import Hint
from .model import PlatformVariant, Reason, Rejected, Short, ShortsConfig, ShortsResult
from .platforms import Insets, PlatformProfile
from .selection import Candidate, Entry, Source, Span, exact, to_frames

CREATED_BY = "short_form/0.1"
BAD_INPUT = (KeyError, TypeError, ValueError, AttributeError, OverflowError, ZeroDivisionError, TimebaseError)
BACKENDS = ("local", "resolve")
TITLE_POSITION = "upper_third"
# Estimates for the safe-area check only, the same ones local_render/text.py uses to fit its text.
TITLE_SIZE = 0.08           # letter height as part of the frame's shorter side
LETTER_WIDTH, LINE_HEIGHT, SIDE_MARGIN = 0.56, 1.15, 0.07
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,25}$")      # leaves room for the "short-" prefix within 32 characters


def derive_shorts(brief: Any, inventory: Mapping[str, Any], transcript: Mapping[str, Sequence[Mapping[str, Any]]], *,
                  config: ShortsConfig = ShortsConfig(), backend: str = "local", project_slug: str | None = None,
                  subject_hints: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
                  quiet: Mapping[str, Sequence[tuple[float, float]]] | None = None,
                  material: Material | None = None) -> ShortsResult:
    """Never raises on bad data: unusable input becomes a coded problem or a refused concept.

    `inventory` is the one of `edit_plan.planner`; each source also needs `width` and `height`, the size of the picture
    as DISPLAYED (after rotation and pixel aspect). A source without them is refused: its shape is never assumed.
    A transcript row may carry `words` (`start_frame`, `end_frame`, `text`), which then time the captions.
    `subject_hints`: `{source_id: [{"start_s", "end_s", "x", "width" (optional)}]}`; `x` is the subject's centre and
    `width` its width, both as parts (0..1) of the source picture's width.
    `quiet`: `{source_id: [(start_s, end_s)]}`, silence MEASURED in the sound. Long pauses are shortened only there.
    `material`: the creative_director `Material` the brief was planned from. With it the brief is verified against its
    evidence and the words and speaker of every segment are compared; without it only those of the brief's moments."""
    problems: list[Reason] = []
    done = lambda shorts=(), rejected=(): ShortsResult(tuple(shorts), tuple(rejected), tuple(problems), config.platforms)
    if backend not in BACKENDS:
        problems.append(Reason("BACKEND_UNKNOWN", f"{backend!r} is not one of {BACKENDS}"))
        return done()
    plain = to_plain(brief)
    faults = validate_brief_dict(plain, material)
    if faults:
        problems.append(Reason("BRIEF_INVALID", f"{len(faults)} problem(s), first: {faults[0]}"))
        return done()
    if plain["status"] != "ok":
        problems.append(Reason("BRIEF_UNUSABLE", f"the brief's status is {plain['status']!r}"))
        return done()
    sources = _sources(inventory, problems)
    words = _transcript(transcript, problems)
    hints = _hints(subject_hints, sources, config, problems)
    silence = _quiet(quiet, sources, problems)
    known = None if material is None else {s.segment_id: (s.text, s.speaker) for s in material.segments}
    creators = frozenset({"creator"} if material is None else material.creator_speakers or ())
    build = _Builder(config, backend, project_slug or plain["project_id"] or "unassigned", plain["brief_id"],
                     brief_hash(plain), {k: v for k, v in transcript.items() if k in words} if words else {}, hints)

    rejected: list[Rejected] = []
    candidates: list[Candidate] = []
    for concept in plain["short_concepts"]:
        cid = concept["concept_id"]
        if not _ID.fullmatch(cid):
            rejected.append(Rejected(cid, (Reason("CONCEPT_ID_INVALID", "the id cannot be used in a plan id"),)))
            continue
        try:
            cand, why = selection.evaluate(concept, plain["moments"], sources, words, config, silence, known,
                                            creators)
        except BAD_INPUT as exc:
            cand, why = None, [Reason("CONCEPT_INVALID", f"{type(exc).__name__}: {exc}")]
        if cand is None:
            rejected.append(Rejected(cid, tuple(why)))
        else:
            candidates.append(cand)

    chosen: list[Candidate] = []
    shorts: list[Short] = []

    def consider(cand: Candidate) -> None:
        reason = selection.duplicate_of(cand, chosen)
        if reason is None and len(chosen) >= config.max_shorts:
            reason = Reason("LOWER_RANKED", f"{config.max_shorts} better-scoring shorts were already chosen")
        if reason is None:
            try:
                short, reason = build.short(cand)
            except BAD_INPUT as exc:
                short, reason = None, Reason("CONCEPT_INVALID", f"{type(exc).__name__}: {exc}")
            if short is not None:
                chosen.append(cand)
                shorts.append(short)
                return
        rejected.append(Rejected(cand.concept_id, (reason,)))

    ranked = sorted(candidates, key=lambda c: (-c.score, c.source.source_id, c.spans[0].start))
    for cand in (c for c in ranked if not c.concept["promotes_long_form"]):
        consider(cand)
    allowed = selection.promotional_allowance(len(shorts), config.max_promotional_share)
    for cand in (c for c in ranked if c.concept["promotes_long_form"]):
        if sum(c.concept["promotes_long_form"] for c in chosen) >= allowed:
            rejected.append(Rejected(cand.concept_id, (Reason(
                "PROMOTIONAL_LIMIT", f"only {allowed} promotional short(s) may join the independent ones"),)))
        else:
            consider(cand)
    return done(shorts, rejected)


# ----------------------------------------------------------------------------- input

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _sources(inventory: Any, problems: list[Reason]) -> dict[str, Source]:
    out: dict[str, Source] = {}
    items = inventory.get("sources") if isinstance(inventory, Mapping) else None
    if not isinstance(items, (list, tuple)):
        problems.append(Reason("INVENTORY_INVALID", "the inventory needs a list 'sources'"))
        return out
    for n, s in enumerate(items):
        try:
            if s.get("origin", "creator_recording") != "creator_recording" or s.get("is_still", False) \
                    or not s.get("has_video", True) or not s.get("has_audio", True):
                continue                                     # not the creator speaking on camera: never a short's base
            rate, exact_rate = selection.source_rate(s["frame_rate"])
            if s["source_id"] in out or not _is_int(s["duration_frames"]) or s["duration_frames"] < 1:
                raise ValueError("duplicate source_id or bad duration_frames")
            w, h = s.get("width"), s.get("height")
            if w is None or h is None:
                problems.append(Reason("SOURCE_SIZE_MISSING", f"source {s['source_id']!r} has no width and height; "
                                                              "without them no crop can be computed"))
                continue
            if not all(_is_int(v) and 1 <= v <= 65536 for v in (w, h)):
                raise ValueError(f"bad picture size {w!r}x{h!r}")
            out[s["source_id"]] = Source(s["source_id"], s["path"], exact_rate, rate, s["duration_frames"],
                                         s["content_hash"], (w, h))
        except BAD_INPUT as exc:
            problems.append(Reason("SOURCE_INVALID", f"inventory source {n}: {type(exc).__name__}: {exc}"))
    return out


def _transcript(transcript: Any, problems: list[Reason]) -> dict[str, list[Entry]]:
    if not isinstance(transcript, Mapping):
        problems.append(Reason("TRANSCRIPT_INVALID", "the transcript must map source ids to segments"))
        return {}
    out: dict[str, list[Entry]] = {}
    for sid, items in transcript.items():
        try:
            entries = []
            for e in items:
                a, b, text = e["start_frame"], e["end_frame"], e["text"]
                if not (_is_int(a) and _is_int(b) and 0 <= a < b and isinstance(text, str)):
                    raise ValueError(f"segment {len(entries)} needs whole frames 0 <= start < end and a text")
                entries.append(Entry(a, b, text, _word_starts(e.get("words"), text, a, b),
                                     None if e.get("speaker") is None else str(e["speaker"])))
            out[sid] = sorted(entries, key=lambda e: (e.start, e.end))
        except BAD_INPUT as exc:
            problems.append(Reason("TRANSCRIPT_INVALID", f"source {sid!r}: {type(exc).__name__}: {exc}"))
    return out


def _letters(text: str) -> str:
    return re.sub(r"\W", "", text).casefold()


def _word_starts(words: Any, text: str, a: int, b: int) -> tuple[int, ...] | None:
    """Word times only if they fit the text word for word and never run backwards; otherwise they are not used."""
    shown = text.split()
    if not isinstance(words, (list, tuple)) or len(words) != len(shown) or not shown:
        return None
    out: list[int] = []
    for w, s in zip(words, shown):
        if not isinstance(w, Mapping) or not _is_int(w.get("start_frame")) or _letters(str(w.get("text", ""))) != _letters(s) \
                or not (out[-1] if out else a) <= w["start_frame"] < b:
            return None
        out.append(w["start_frame"])
    return tuple(out)


def _hints(hints: Any, sources: Mapping[str, Source], cfg: ShortsConfig, problems: list[Reason]) -> dict[str, list[Hint]]:
    if hints is None:
        return {}
    if not isinstance(hints, Mapping):
        problems.append(Reason("HINT_INVALID", "subject hints must map source ids to lists"))
        return {}
    out: dict[str, list[Hint]] = {}
    for sid, items in hints.items():
        if sid not in sources:
            problems.append(Reason("HINT_INVALID", f"hints for {sid!r} ignored: it is not a usable creator recording"))
            continue
        for n, h in enumerate(items if isinstance(items, (list, tuple)) else (items,)):
            try:
                x, width = exact(h["x"]), exact(h["width"] if h.get("width") is not None else cfg.assumed_subject_width)
                a = to_frames(h["start_s"], sources[sid].rate, "floor")
                b = to_frames(h["end_s"], sources[sid].rate, "ceil")
                if not (0 <= x <= 1 and 0 < width <= 1 and 0 <= a < b):
                    raise ValueError("needs 0 <= x <= 1, 0 < width <= 1 and 0 <= start_s < end_s")
                out.setdefault(sid, []).append(Hint(a, b, x, max(Fraction(0), x - width / 2),
                                                    min(Fraction(1), x + width / 2), h.get("estimated") is True))
            except BAD_INPUT as exc:
                problems.append(Reason("HINT_INVALID", f"source {sid!r}, hint {n} ignored: {type(exc).__name__}: {exc}"))
    return out


def _quiet(quiet: Any, sources: Mapping[str, Source], problems: list[Reason]) -> dict[str, list[tuple[int, int]]]:
    """Measured silence as disjoint frame ranges, rounded inwards. One bad entry drops its source: the pauses then stay."""
    if quiet is None:
        return {}
    if not isinstance(quiet, Mapping):
        problems.append(Reason("QUIET_INVALID", "measured quiet must map source ids to lists of (start_s, end_s)"))
        return {}
    out: dict[str, list[tuple[int, int]]] = {}
    for sid, items in quiet.items():
        if sid not in sources:
            continue                                        # it cannot give a short either
        try:
            got: list[tuple[int, int]] = []
            for start_s, end_s in sorted(items):
                if not 0 <= start_s < end_s:
                    raise ValueError("needs 0 <= start_s < end_s")
                a, b = to_frames(start_s, sources[sid].rate, "ceil"), to_frames(end_s, sources[sid].rate, "floor")
                if got and a <= got[-1][1]:
                    got[-1] = (got[-1][0], max(b, got[-1][1]))
                elif a < b:
                    got.append((a, b))
            out[sid] = got
        except BAD_INPUT as exc:
            problems.append(Reason("QUIET_INVALID", f"source {sid!r}: {type(exc).__name__}: {exc}; its pauses are kept"))
    return out


# ----------------------------------------------------------------------------- plan

def _kept(start: int, end: int, removed: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """`[start, end)` without the removed ranges (disjoint, in order)."""
    out = []
    for a, b in removed:
        if b <= start or a >= end:
            continue
        if a > start:
            out.append((start, a))
        start = max(start, b)
    return out + ([(start, end)] if start < end else [])


class _Builder:
    def __init__(self, cfg: ShortsConfig, backend: str, slug: str, brief_id: str, digest: str, transcript: Mapping,
                 hints: Mapping[str, list[Hint]]):
        self.cfg, self.backend, self.slug = cfg, backend, slug
        self.brief_id, self.digest, self.transcript, self.hints = brief_id, digest, transcript, hints
        self.frame = (cfg.width, cfg.height)

    def short(self, c: Candidate) -> tuple[Short | None, Reason | None]:
        cfg, cid, src = self.cfg, c.concept_id, c.source
        flags = list(c.flags)
        why = lambda text: Rationale(text, brief_item_id=cid)
        segments, framings, spoken = self._segments(c, why, flags)
        total = c.frames
        hook = c.concept["hook_moment_id"]
        markers = [Marker("mk1", 0, why(f"start of short {cid}" + (f", hook {hook}" if hook else ", no hook found")),
                          name="Start")]
        starts = [s.record_in for s in segments]
        for n, jump in enumerate(c.checks["jumps"], 2):
            at = next(r for s, r in zip(segments, starts) if s.source_in == jump["source_to_frame"])
            markers.append(Marker(f"mk{n}", at, why("the recording jumps here; check that the meaning is unchanged"),
                                  name="Jump", color="Red",
                                  note=f"{jump['speech_segments_left_out']} spoken segment(s) left out"))
        tracks = [Track("v1", "video", 1), Track("a1", "audio", 1)]
        caps = self._captions(c, spoken, why) if cfg.captions else []
        if caps:
            tracks.append(Track("v2", "video", 2))
        title = None
        if cfg.hook_title and c.concept["title"].strip():
            title = c.concept["title"].strip()
            index = len(tracks)
            tracks.append(Track(f"v{index}", "video", index))
            segments.append(Segment(
                "title1", "title", f"v{index}", 0, why("the brief's label for this short, not the creator's words"),
                title_text=title, title_position=TITLE_POSITION,
                title_duration_frames=min(total, max(1, to_frames(cfg.hook_title_s, src.rate, "floor")))))
            flags.append(Reason("TITLE_IS_A_LABEL", f"the on-screen title {title!r} was not said by the creator"))
        plan_id = f"short-{cid}"
        usable = [p for p, fit in zip(cfg.platforms, c.platforms) if fit["ok"]]
        exports = [ExportTarget(f"export-{n}", cfg.export_directory, f"{plan_id}_{p.key}")
                   for n, p in enumerate(usable, 1)] if cfg.export_directory else []
        qc = [QCExpectation("qc-duration", "total_duration_frames", "planned total length", {"frames": total}),
              QCExpectation("qc-rate", "frame_rate", "timeline frame rate",
                            {"num": src.rate_value.num, "den": src.rate_value.den}),
              QCExpectation("qc-res", "resolution", "vertical frame", {"width": cfg.width, "height": cfg.height}),
              QCExpectation("qc-gaps", "no_gaps_on_base_tracks", "no gaps on V1/A1"),
              QCExpectation("qc-src", "sources_unmodified", "originals unchanged (hash compare)")]
        if caps:
            qc.append(QCExpectation("qc-captions", "captions_match_transcript", "every caption quotes its transcript range"))
        plan = EditPlan(
            version=SCHEMA_VERSION,
            meta=PlanMeta(self.slug, plan_id, CREATED_BY, self.brief_id, self.digest),
            timeline=TimelineSettings(f"{self.slug} {plan_id}", src.rate_value, cfg.width, cfg.height),
            sources=(SourceEntry(src.source_id, src.path, src.rate_value, src.duration_frames, src.content_hash,
                                 "creator_recording"),),
            tracks=tuple(tracks), segments=tuple(segments), markers=tuple(markers), captions=tuple(caps),
            qc_expectations=tuple(qc), exports=tuple(exports))

        reports = {b: validate_plan(plan, export_allowlist=cfg.export_allowlist, transcript=self.transcript, backend=b)
                   for b in BACKENDS}
        mine = reports[self.backend]
        if not mine.ok:
            return None, Reason("PLAN_INVALID", "; ".join(f"{i.code} {i.path}: {i.message}" for i in mine.errors[:5]))

        safe = {p.key: self._safe_area(p, caps, title) for p in usable}
        for key, areas in safe.items():
            for area in areas:
                if not area["ok"]:
                    flags.append(Reason("SAFE_AREA", f"{key}: the {area['item']} may sit under the platform's controls "
                                                     f"({area['overlap_px']})"))
        seconds = round(float(total / src.rate.value), 3)
        variants = tuple(PlatformVariant(p.key, f"{plan_id}_{p.key}", cfg.width, cfg.height, seconds,
                                         all(a["ok"] for a in safe[p.key]), tuple(fit["cautions"]))
                         for p, fit in zip(cfg.platforms, c.platforms) if fit["ok"])
        for f in framings:
            flags += [Reason(code, message) for code, message in f.pop("flags")]
        checks = dict(c.checks)
        checks["platforms_excluded"] = {f["platform"]: [{"code": i.code, "message": i.message} for i in f["issues"]]
                                        for f in c.platforms if not f["ok"]}
        checks["framing"] = framings
        checks["captions"] = self._caption_check(caps, c)
        checks["safe_area"] = safe
        checks["backends"] = {b: {"ok": r.ok, "errors": sorted(set(r.codes("error"))),
                                  "warnings": sorted(set(r.codes("warning")))} for b, r in reports.items()}
        checks["flags"] = [{"code": f.code, "message": f.message} for f in dict.fromkeys(flags)]
        return Short(cid, plan, variants, checks), None

    def _segments(self, c: Candidate, why, flags: list[Reason]):
        cfg, src = self.cfg, c.source
        travel = exact(cfg.max_subject_travel)
        window = framing.window_width(src.size, self.frame)
        out: list[Segment] = []
        checks: list[dict[str, Any]] = []
        spoken: list[tuple[Entry, int]] = []            # (transcript entry, its first timeline frame)
        cursor = 0
        for n, span in enumerate(c.spans):
            pieces = framing.split_for_subject(
                span.start, span.end, span.pauses(max(1, math.ceil(exact(cfg.min_pause_s) * src.rate.value))),
                self.hints.get(src.source_id, ()), window=window, max_travel=travel,
                min_piece=to_frames(cfg.min_framing_s, src.rate, "ceil"))
            # a framing change in a pause that is shortened happens exactly where the picture jumps anyway
            meet = {(p + q) // 2: a for p, q in span.pauses(1) for a, b in span.removed if p <= a and b <= q}
            for e in span.entries:
                spoken.append((e, cursor + span.at(e.start)))
            for piece in pieces:
                f = framing.frame_piece(piece, src.size, self.frame, max_travel=travel)
                text = f"range {n + 1} of concept {c.concept_id}, whole transcript segments with small handles"
                if len(pieces) > 1:
                    text += "; framing changes follow the subject"
                if span.removed:
                    text += "; measured silence between segments is shortened"
                for a, b in _kept(meet.get(piece.start, piece.start), meet.get(piece.end, piece.end), span.removed):
                    sid = f"seg{len(out) + 1}"
                    out.append(Segment(sid, "dialogue", "v1", cursor, why(text), source_id=src.source_id,
                                       source_in=a, source_out=b, range_convention="exclusive_out",
                                       media="video_audio", audio_track_id="a1", speaker="creator", transform=f.transform))
                    checks.append({"segment_id": sid, "layout": f.layout, "basis": f.basis,
                                   "visible_width": list(f.visible), "scale": f.scale, "flags": f.flags})
                    cursor += b - a
        return out, checks, spoken

    def _captions(self, c: Candidate, spoken, why) -> list[Caption]:
        cfg, src = self.cfg, c.source
        least = max(1, to_frames(cfg.min_caption_s, src.rate, "floor"))
        out: list[Caption] = []
        free = 0                                        # captions share one track, overlapping speech must not
        for entry, at in spoken:
            end = at + entry.end - entry.start
            starts = None if entry.word_starts is None else [at + w - entry.start for w in entry.word_starts]
            for a, b, text in captions.time_chunks(entry.text, max(at, free), end, max_chars=cfg.max_caption_chars,
                                                   min_frames=least, word_starts=starts):
                out.append(Caption(f"cap{len(out) + 1}", text, "v2", a, b - a,
                                   why("verbatim words of the transcript"),
                                   TranscriptRange(src.source_id, entry.start, entry.end)))
            free = max(free, end)
        return out

    def _caption_check(self, caps: list[Caption], cand: Candidate) -> dict[str, Any]:
        speeds = [len(c.text) / float(c.duration_frames / cand.source.rate.value) for c in caps]
        timed = [e.word_starts is not None for s in cand.spans for e in s.entries if e.text.strip()]
        return {"count": len(caps), "longest_chars": max((len(c.text) for c in caps), default=0),
                "shortest_s": round(min((float(c.duration_frames / cand.source.rate.value) for c in caps), default=0.0), 3),
                "highest_chars_per_s": round(max(speeds, default=0.0), 1),
                "timing": "word times" if all(timed) else "estimated from text length" if not any(timed)
                          else "word times where the transcript has them, else estimated"}

    def _safe_area(self, p: PlatformProfile, caps: list[Caption], title: str | None) -> list[dict[str, Any]]:
        """Compares ESTIMATED text boxes (sizes and positions of edit_plan.capability) with the platform's insets."""
        insets: Insets = p.safe_insets.value
        items = []
        if caps:
            items.append(("captions", caption_center(*self.frame), caption_size(*self.frame), max(len(c.text) for c in caps)))
        if title:
            items.append(("title", TITLE_CENTERS[TITLE_POSITION],
                          TITLE_SIZE * min(self.frame) / self.frame[1], len(title)))
        out = []
        w, h = self.frame
        for name, (cx, cy), size, chars in items:
            run, usable = chars * LETTER_WIDTH * size * h, w * (1 - 2 * SIDE_MARGIN)
            half_w = math.ceil(min(run, usable) / 2)
            half_h = math.ceil(math.ceil(run / usable) * LINE_HEIGHT * size * h / 2)
            x, y = round(cx * w), round((1 - cy) * h)
            over = {"left": insets.left - (x - half_w), "right": x + half_w - (w - insets.right),
                    "top": insets.top - (y - half_h), "bottom": y + half_h - (h - insets.bottom)}
            over = {k: v for k, v in over.items() if v > 0}
            out.append({"item": name, "ok": not over, "overlap_px": over, "box": [x - half_w, y - half_h, x + half_w, y + half_h],
                        "basis": "estimated text size; insets " + ("from an official page" if p.safe_insets.confirmed
                                                                   else "are an implementer default")})
        return out
