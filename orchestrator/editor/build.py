"""build_edit: creative brief + transcript + measured quiet + cleared assets -> a reasoned, validated edit plan.

Order of work: check the inputs, take the arc's ranges, tighten and cut inside each range (pacing.py), lay the kept
parts end to end on V1/A1, then add labels, pictures, music and captions (overlays.py), then validate. The words, their
order inside a range and the originals are never changed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Mapping, Sequence

from creative_director import CreativeDirector
from creative_director.schema import to_plain
from edit_plan import PlanSchemaError, frames, paths
from edit_plan.issues import ValidationReport, error, warning
from edit_plan.planner import brief_hash
from edit_plan.schema import (SCHEMA_VERSION, EditPlan, Marker, PlanMeta, QCExpectation, Rate, Rationale, Segment,
                              SourceEntry, TimelineSettings, Track)
from edit_plan.validate import BACKENDS, validate_plan

from . import overlays as ov
from .inputs import Entry, Refusal, parse_assets, parse_audio, parse_transcript, source_entry, to_frame
from .model import EditorConfig, EditorResult, Log
from .pacing import UNPROTECTED_KINDS, SourceContext, Span, edit_range
from .text import norm

EDITOR_ID = "editor/0.1"
_PAUSE_NOTE = re.compile(r"^pause (\S+)")
_GENERIC_NOTE = re.compile(r"pause \S+ \([\d.]+s\): keep unless audio shows it is dead air")
_ON_CAMERA = re.compile(r"\bon[- ]camera\b", re.I)
SETUP_S, REACTION_S = Fraction(4), Fraction(3)      # the Creative Director's own distances for setup and reaction


@dataclass(frozen=True)
class _Range:
    """One chosen range in source frames, with the transcript entries inside it."""
    section_id: str
    source_id: str
    start: int
    end: int
    entries: tuple[Entry, ...]
    opener: bool
    sections: Mapping[int, str] | None = None       # full coverage: the section of each entry, by entry index

    def section(self, e: Entry) -> str:
        return self.section_id if self.sections is None else self.sections[e.index]


def build_edit(brief: Any, inventory: Mapping[str, Any], transcript: Mapping[str, Sequence[Mapping[str, Any]]], *,
               audio: Mapping[str, Sequence[Mapping[str, Any]]] | None = None, assets: Sequence[Mapping[str, Any]] = (),
               config: EditorConfig = EditorConfig(), backend: str = "local", plan_id: str = "plan-1",
               project_slug: str | None = None) -> EditorResult:
    """Build the edit. Bad input never raises: the result then has `plan=None` and an EDITOR_* error in `report`."""
    decisions = Log("d")
    try:
        return _build(brief, inventory, transcript, audio, assets, config, backend, plan_id, project_slug, decisions)
    except Refusal as exc:
        problems = exc.problems
    except (LookupError, StopIteration, TypeError, ValueError, AttributeError, OverflowError, frames.TimebaseError) as exc:
        problems = (("EDITOR_INPUT_INVALID", f"{type(exc).__name__}: {exc}"),)
    return EditorResult(None, ValidationReport(issues=tuple(error(c, "/", m) for c, m in problems)), tuple(decisions.items))


def _build(brief, inventory, transcript, audio, assets, cfg, backend, plan_id, project_slug, decisions) -> EditorResult:
    if backend not in BACKENDS:
        raise Refusal(("EDITOR_BACKEND_UNKNOWN", f"backend {backend!r} is not one of {', '.join(BACKENDS)}"))
    b = to_plain(brief)
    arc = _arc(b)
    listed = [source_entry(s) for s in inventory.get("sources", ())]
    sources = {s.source_id: s for s in listed}
    if len(sources) < len(listed):
        raise Refusal(("EDITOR_INVENTORY_INVALID", "the inventory uses the same source_id for more than one entry"))
    if not sources:
        raise Refusal(("EDITOR_NO_SOURCES", "the inventory has no sources"))
    spoken = parse_transcript(transcript, sources)
    quiet = parse_audio(audio, sources)
    suggestions = Log("s")
    warnings: list[tuple[str, str]] = []

    full = cfg.coverage == "full"
    wanted = _full_sources(b, sources, spoken, transcript, decisions, warnings) if full else \
        sorted({u["ref"]["source_id"] for s in arc["sections"] for u in s["ranges"]})
    contexts = _contexts(b, arc, wanted, sources, spoken, quiet)
    if full:
        ranges = _full_ranges(b, arc, contexts, cfg, decisions, warnings)
    else:
        ranges = _ranges(b, arc, sources, spoken, contexts, cfg, decisions)
        _check_speakers(b, ranges, contexts)
        ranges = [x for r in ranges for x in _creator_only(b, r, contexts[r.source_id], decisions, warnings)]
    _check_words(b, ranges, spoken, contexts)
    if (full and any(s["unverified_segments"] for s in b["sources"] if s["source_id"] in contexts)) or any(u["ref"]["verification"] != "reviewed" for s in arc["sections"] for u in s["ranges"]) or \
            any(e.reviewed is False for r in ranges for e in r.entries):
        warnings.append(("EDITOR_TRANSCRIPT_UNREVIEWED", "the edit relies on transcript text nobody has reviewed; check the "
                         "wording before trusting repeat cuts or showing captions"))
    for sid in sorted({r.source_id for r in ranges}):
        if not spoken.get(sid):
            warnings.append(("EDITOR_NO_TRANSCRIPT", f"source {sid!r} has no transcript entries: its ranges are placed as "
                             "the brief gives them, without any pacing or captions"))

    timeline, tl = _timeline(inventory, sources, plan_id)
    segments, placed, spans = [], [], []
    cursor = 0
    removed = Fraction(0)
    section_of = {s["section_id"]: s for s in arc["sections"]}
    for r in ranges:
        ctx = contexts[r.source_id]
        begin, stop = _with_handles(ctx, r, cfg)
        decisions.add("cold_open" if r.opener else "range", "placed", _why(section_of.get(r.section_id), r),
                      (f"{len(r.entries)} transcript entries",), 0.8, source_id=r.source_id, source_in=begin,
                      source_out=stop, brief_item_id=r.section_id)
        kept = [(begin, stop)] if r.opener or not r.entries else \
            edit_range(ctx, r.entries, begin, stop, cfg, r.section, decisions, suggestions)
        if not r.opener:
            _suggest_context(ctx, r, suggestions)
        removed += ctx.seconds(stop - begin - sum(z - a for a, z in kept))
        marks = [(r.section(r.entries[0]) if r.entries else r.section_id, cursor)]       # (section, where it begins)
        for a, z in kept:
            n = frames.timeline_duration(z - a, ctx.rate, tl)
            for e in r.entries:
                if a <= e.start < z:
                    guard = "the cold open is shown untouched" if r.opener else None
                    moment = ctx.protection(e.start, e.end)
                    p = ov.Placed(r.source_id, e, r.section(e), cursor + frames.timeline_duration(e.start - a, ctx.rate, tl),
                                  cursor + min(n, frames.timeline_duration(min(e.end, z) - a, ctx.rate, tl)), cursor, a,
                                  ctx.rate, tl, guard or (moment.why if moment else None),
                                  _explains(b, ctx, e))
                    placed.append(p)
                    if p.section_id != marks[-1][0]:
                        marks.append((p.section_id, p.start))
            segments.append(Segment(f"seg{len(segments) + 1}", "dialogue", "v1", cursor,
                                    Rationale(_why(section_of.get(r.section_id), r),
                                              next((r.section(e) for e in r.entries if a <= e.start < z), r.section_id)), source_id=r.source_id,
                                    source_in=a, source_out=z, range_convention="exclusive_out", media="video_audio",
                                    audio_track_id="a1", speaker="creator"))
            cursor += n
        for (item, at), (_, until) in zip(marks, marks[1:] + [("", cursor)]):
            title = section_of[item]["title"] if item in section_of else "Cold open" if r.opener else "Lead-in"
            if spans and spans[-1].section_id == item:
                spans[-1] = replace(spans[-1], end=until)
            else:
                spans.append(ov.SectionSpan(item, title, at, until, r.opener))
    for ctx in contexts.values():
        for p in ctx.named_pauses:
            if p.is_pause and not any(r.source_id == ctx.source_id and r.start <= p.start and p.end <= r.end for r in ranges):
                decisions.add("pause", "cut", "the chosen ranges leave this pause out; only the room around the "
                              f"neighbouring words is kept ({p.why})", (), 0.9, source_id=ctx.source_id, source_in=p.start,
                              source_out=p.end)
    if not cursor:
        raise Refusal(("EDITOR_NOTHING_TO_PLACE", "the chosen arc has no ranges with a usable length"))
    spans = [s for s in spans if s.end > s.start]
    placed = [p for p in placed if p.end > p.start]

    # ---- overlays, each on its own track; a track is declared only when something is on it
    zones = ov.protected_zones(placed, cursor)
    usable = parse_assets(assets, sources, decisions)
    for a in usable:
        if a.kind in ("title_card", "label", "sfx"):
            decisions.add("asset", "skipped", f"{a.asset_id}: a {a.kind} is not placed automatically; its timing needs a "
                          "creative decision", (), 0.9)
    needs = ov.visual_needs(placed, spans, zones, tl, cfg)
    pictures, covered = ov.place_pictures(usable, placed, spans, zones, needs, tl, cfg, backend, "broll", decisions)
    labels = ov.place_labels(spans, zones, tl, cfg, "titles", decisions)
    captions = ov.place_captions(placed, cfg, "captions", decisions) if cfg.captions else []
    music = ov.place_music(usable, cursor, tl, cfg, backend, "music", spans[0].section_id, decisions)
    tracks = [Track("v1", "video", 1)]
    for name, items in (("broll", pictures), ("titles", labels), ("captions", captions)):
        if items:
            tracks.append(Track(name, "video", len(tracks) + 1))
    tracks.append(Track("a1", "audio", 1))
    if music:
        tracks.append(Track("music", "audio", 2))
    segments += pictures + labels + music

    rate = timeline.frame_rate
    qc = [QCExpectation("qc-duration", "total_duration_frames", "planned total length", {"frames": cursor}),
          QCExpectation("qc-rate", "frame_rate", "timeline frame rate", {"num": rate.num, "den": rate.den}),
          QCExpectation("qc-res", "resolution", "timeline resolution", {"width": timeline.width, "height": timeline.height}),
          QCExpectation("qc-gaps", "no_gaps_on_base_tracks", "no gaps on V1/A1"),
          QCExpectation("qc-src", "sources_unmodified", "originals unchanged (hash compare)")]
    if captions:
        qc.append(QCExpectation("qc-captions", "captions_match_transcript", "every caption quotes its transcript range"))
    used = {s.source_id for s in segments}
    plan = EditPlan(SCHEMA_VERSION,
                    PlanMeta(project_slug or b.get("project_id") or "unassigned", plan_id, EDITOR_ID, b["brief_id"],
                             brief_hash(b)),
                    timeline, tuple(s for s in [*sources.values(), *(a.source for a in usable)] if s.source_id in used),
                    tuple(tracks), tuple(segments),
                    markers=tuple(Marker(f"mk{i + 1}", s.start, Rationale(f"start of section {s.section_id!r}", s.section_id),
                                         " ".join(s.title.split())[:60]) for i, s in enumerate(spans)),
                    captions=tuple(captions), qc_expectations=tuple(qc))
    try:
        EditPlan.from_dict(plan.to_dict())
    except PlanSchemaError as exc:              # only values passed through from the inventory or the ids can cause this
        raise Refusal(("EDITOR_INVENTORY_INVALID", f"{exc.path}: {exc.message}")) from None
    quoted = {sid: [{"start_frame": e.start, "end_frame": e.end, "text": e.text} for e in es] for sid, es in spoken.items()}
    stats = _stats(ranges, placed, spoken, contexts, cursor, tl, decisions, removed)
    if stats["speech_left_out_s"] and not full:
        warnings.append(("EDITOR_SPEECH_NOT_CHOSEN", f"the brief's arc (or a missing speaker label) leaves out {stats['speech_left_out_s']:g} s of "
                         f"speech in the sources it uses ({stats['speech_chosen_s']:g} s chosen); the editor does not "
                         "add ranges the brief did not choose"))
    report = validate_plan(plan, transcript=quoted, backend=backend)
    report = replace(report, issues=report.issues + tuple(warning(c, "/", m) for c, m in warnings))
    return EditorResult(plan, report, tuple(decisions.items), tuple(suggestions.items),
                        ov.open_needs(needs, covered, tl, cfg), stats)


# ----------------------------------------------------------------------------- brief

def _arc(b: Any) -> dict:
    if not isinstance(b, dict):
        raise Refusal(("EDITOR_BRIEF_INVALID", "the brief must be a StoryBrief or its to_dict() form"))
    problems = CreativeDirector.validate(b)
    if problems:
        raise Refusal(("EDITOR_BRIEF_INVALID", f"the brief fails its own validation: {'; '.join(problems[:3])}"))
    if b["status"] != "ok":
        raise Refusal(("EDITOR_BRIEF_UNUSABLE", f"the brief's status is {b['status']!r}, not 'ok'"))
    arc = next((a for a in b["arcs"] if a["arc_id"] == b["recommended_arc_id"]), None)
    if arc is None:
        raise Refusal(("EDITOR_NO_ARC", "the brief recommends no long-form arc"))
    return arc


def _contexts(b, arc, wanted, sources, spoken, quiet) -> dict[str, SourceContext]:
    """What each used source must keep: protected moments, pauses the brief names, and all moments."""
    out = {}
    pauses = {p["pause_id"]: p for p in b["pauses"]}
    noted: dict[str, list[str]] = {}            # pause or moment id -> the brief's notes about it
    whole_sections: list[tuple[dict, str]] = []
    for s in arc["sections"]:
        for note in s["preserve"]:
            m = _PAUSE_NOTE.match(note)
            ids = [m.group(1)] if m and m.group(1) in pauses else \
                [x["moment_id"] for x in b["moments"] if re.search(rf"\b{re.escape(x['moment_id'])}\b", note)] + \
                [p for p in pauses if re.search(rf"\b{re.escape(p)}\b", note)]
            for i in ids:
                noted.setdefault(i, []).append(note)
            if not ids:                         # a free-text wish we cannot locate: keep every pause of that section
                whole_sections += [(u["ref"], note) for u in s["ranges"]]
    for sid in wanted:
        if sid not in sources:
            raise Refusal(("EDITOR_UNKNOWN_SOURCE", f"the brief uses source {sid!r}, which is not in the inventory"))
        if not (sources[sid].has_video and sources[sid].has_audio):
            raise Refusal(("EDITOR_SOURCE_NOT_AV", f"source {sid!r} has no {'sound' if sources[sid].has_video else 'picture'}; "
                           "the spoken edit needs recordings with picture and sound"))
        rate = frames.to_rate(sources[sid].frame_rate)
        entries = spoken.get(sid, [])

        def span(d: dict, why: str, conditional: bool = False) -> Span:
            a, z = to_frame(d["start_s"], rate, "floor"), to_frame(d["end_s"], rate, "ceil")
            inside = [e for e in entries if 2 * a <= e.start + e.end < 2 * z]
            if inside and "pause_id" not in d:  # the transcript's own frames count (rounding may differ by a frame)
                a, z = inside[0].start, max(e.end for e in inside)
            return Span(a, z, why, conditional, "pause_id" in d)

        moments, protected = [], []
        for m in b["moments"]:
            if m["ref"]["source_id"] != sid:
                continue
            what = f"{m['moment_id']} ({m['kind'].replace('_', ' ')})"
            moments.append(span(m["ref"], what))
            text = " ".join((m["interpretation"], m["rationale"], *noted.get(m["moment_id"], ())))
            if m["kind"] not in UNPROTECTED_KINDS or m["moment_id"] in noted or _ON_CAMERA.search(text):
                protected.append(moments[-1])
        named = [span(p, "; ".join(dict.fromkeys(noted[i])), all(_GENERIC_NOTE.fullmatch(n) for n in noted[i])) for i, p in pauses.items() if i in noted and p["source_id"] == sid]
        named += [span(ref, note) for ref, note in whole_sections if ref["source_id"] == sid]
        out[sid] = SourceContext(sid, rate, sources[sid].duration_frames, entries, quiet.get(sid), tuple(protected), tuple(named), tuple(moments))
    return out


def _moments(b, ctx: SourceContext) -> list[tuple[dict, Span]]:
    """The brief's moments of one source with their frame spans (`_contexts` keeps the brief's order)."""
    return list(zip((m for m in b["moments"] if m["ref"]["source_id"] == ctx.source_id), ctx.moments))


def _fits(entries: Sequence[Entry], a: int, z: int) -> bool:
    """The span starts where some entry starts and ends where some entry ends (one frame of rounding allowed)."""
    return any(abs(e.start - a) <= 1 for e in entries) and any(abs(e.end - z) <= 1 for e in entries)


def _range(ref, section_id, opener, sources, spoken, ctx, creator_ids) -> _Range:
    total = sources[ref["source_id"]].duration_frames
    a, z = to_frame(ref["start_s"], ctx.rate, "floor"), min(to_frame(ref["end_s"], ctx.rate, "ceil"), total)
    if a >= z:
        raise Refusal(("EDITOR_RANGE_OUTSIDE_SOURCE", f"section {section_id!r} uses {ref['start_s']:g}-{ref['end_s']:g} s of "
                       f"{ref['source_id']!r}, which has only {float(ctx.seconds(total)):g} s"))
    inside = tuple(e for e in spoken.get(ref["source_id"], ()) if 2 * a <= e.start + e.end < 2 * z)
    if ctx.entries:
        if not inside or not _fits(ctx.entries, a, z):
            raise Refusal(("EDITOR_TRANSCRIPT_MISMATCH", f"section {section_id!r} uses {ref['start_s']:g}-{ref['end_s']:g} s of "
                           f"{ref['source_id']!r}, which does not start and end with entries of this transcript; the brief was "
                           "made from another version of it. Make a new brief"))
        a, z = inside[0].start, max(e.end for e in inside)
    elif not set(ref["segment_ids"]) <= creator_ids:
        raise Refusal(("EDITOR_SPEAKER_NOT_CREATOR", f"source {ref['source_id']!r} has no transcript and section {section_id!r} "
                       "holds speech outside the creator's moments, so nobody can tell who speaks. Needed: its transcript with "
                       "speaker labels"))
    return _Range(section_id, ref["source_id"], a, z, inside, opener)


def _ranges(b, arc, sources, spoken, contexts, cfg, decisions) -> list[_Range]:
    out = []
    creator_ids = _creator_ids(b)
    first = arc["sections"][0]
    has_opener = bool(first["ranges"]) and all(u["reused"] for u in first["ranges"])
    for s in arc["sections"]:
        for u in s["ranges"]:
            ctx = contexts[u["ref"]["source_id"]]
            r = _range(u["ref"], s["section_id"], has_opener and s is first, sources, spoken, ctx,
                       creator_ids)
            r = _whole_moment(b, r, ctx, decisions) if r.opener else r
            if r is not None:
                out.append(r)
    if cfg.force_cold_open and not has_opener:
        r, why = _forced_opener(b, out, sources, spoken, contexts, decisions)
        if r is None:
            decisions.add("cold_open", "skipped", f"a cold open was asked for, but {why}", (), 0.9)
        else:
            out.insert(0, r)
    if not out:
        raise Refusal(("EDITOR_NOTHING_TO_PLACE", "the chosen arc has no ranges"))
    return out


def _full_ranges(b, arc, contexts, cfg, decisions, warnings) -> list[_Range]:
    """Everything the creator is known to say, in recording order. The brief decides nothing about what stays; its
    sections only say where a new part begins. Speech of anyone else, or of nobody known, is left out and recorded."""
    first = arc["sections"][0]
    if cfg.force_cold_open or (first["ranges"] and all(u["reused"] for u in first["ranges"])):
        decisions.add("cold_open", "skipped", "full coverage repeats nothing and moves nothing", (), 1.0)
    out: list[_Range] = []
    for sid, ctx in contexts.items():
        starts = sorted((to_frame(u["ref"]["start_s"], ctx.rate, "floor"), s["section_id"]) for s in arc["sections"]
                        for u in s["ranges"] if u["ref"]["source_id"] == sid and not u["reused"])
        for run in _creator_runs(b, ctx.entries, ctx, decisions, warnings):
            a, z = run[0].start, max(e.end for e in run)
            where = {e.index: next((s for at, s in reversed(starts) if 2 * at <= e.start + e.end), arc["arc_id"]) for e in run}
            out.append(_Range(where[run[0].index], sid, a, z, tuple(run), False, where))
    if not out:
        raise Refusal(("EDITOR_SPEAKER_NOT_CREATOR", "no transcript entry is known to be the creator speaking. Needed: speaker "
                       "labels confirmed by a person, given as 'speaker': 'creator' on the transcript entries"))
    return out


def _full_sources(b, sources, spoken, transcript, decisions, warnings) -> list[str]:
    """The creator's recordings to use, each content once. Whatever cannot be used is recorded and warned about."""
    copies: list[list[str]] = []
    for sid, s in sources.items():
        if s.origin == "creator_recording":
            same = next((ids for ids in copies for o in (sources[ids[0]],) if o.content_hash == s.content_hash
                         or paths.parts_of(o.path) == paths.parts_of(s.path)), None)
            copies.append([sid]) if same is None else same.append(sid)
        elif spoken.get(sid):
            decisions.add("range", "skipped", "its speech is left out: the source is not listed as the creator's own recording",
                          (f"origin: {s.origin}",), 1.0, source_id=sid)
            warnings.append(("EDITOR_SOURCE_LEFT_OUT", f"{len(spoken[sid])} transcript entries of {sid!r} are left out: the "
                             "source is not listed as the creator's own recording"))
    for sid in sorted(str(k) for k in transcript if k not in sources):
        decisions.add("range", "skipped", "its speech is left out: the source is not in the inventory", (), 1.0, source_id=sid)
        warnings.append(("EDITOR_SOURCE_LEFT_OUT", f"{len(transcript.get(sid) or ())} transcript entries of {sid!r} are left "
                         "out: the source is not in the inventory"))
    out = []
    for ids in copies:                          # of equal files, the one the brief says most about; then the first
        usable = [sid for sid in ids if spoken.get(sid)]
        if not usable:
            decisions.add("range", "skipped", "nothing can be used: the recording has no transcript entries", (), 1.0,
                          source_id=ids[0])
            warnings.append(("EDITOR_NO_TRANSCRIPT", f"source {ids[0]!r} has no transcript entries, so the whole recording is "
                             "missing from this edit"))
            continue
        best = max(usable, key=lambda sid: (sum(m["ref"]["source_id"] == sid for m in b["moments"]), -ids.index(sid)))
        out.append(best)
        for sid in ids:
            if sid != best:
                decisions.add("range", "skipped", f"the same recording as {best!r}, which is used", ("same file content or path",),
                              1.0, source_id=sid)
    return [sid for sid in sources if sid in out]


def _creator_ids(b) -> set[str]:
    return {i for m in b["moments"] if m["attribution"] == "creator" for i in m["ref"]["segment_ids"]}


def _is_creator(e: Entry, moments) -> bool:
    heard = {m["attribution"] for m, s in moments if 2 * s.start <= e.start + e.end < 2 * s.end}
    return (e.speaker == "creator" and "other" not in heard) or (e.speaker is None and heard == {"creator"})


def _creator_runs(b, entries: Sequence[Entry], ctx: SourceContext, decisions, warnings) -> list[list[Entry]]:
    """Unbroken stretches of the creator's own lines. Every other line is left out, recorded and warned about."""
    moments = _moments(b, ctx)
    runs: list[list[Entry]] = []
    others: list[list[Entry]] = []
    previous = None                                         # was the last line the creator's?
    for e in entries:
        ours = _is_creator(e, moments)
        group = runs if ours else others
        if previous == ours or (ours and runs and e.start < max(x.end for x in runs[-1])):
            group[-1].append(e)                             # overlapping lines stay in one range: no footage twice
        else:
            group.append([e])
        previous = ours
    for run in others:
        decisions.add("range", "skipped", "not known to be the creator speaking, so it is left out",
                      tuple(f"transcript entry {e.index}: speaker {e.speaker or 'not stated'}" for e in run), 1.0,
                      source_id=ctx.source_id, source_in=run[0].start, source_out=max(e.end for e in run))
    out = [e for run in others for e in run]
    if out:
        names = ", ".join(str(e.index) for e in out[:20]) + (f" and {len(out) - 20} more" if len(out) > 20 else "")
        warnings.append(("EDITOR_SPEECH_NOT_ATTRIBUTED", f"{len(out)} transcript entries of {ctx.source_id!r} are left out "
                         f"because nobody has said that the creator speaks them: {names}"))
    heard = sum(any(e.start < max(x.end for x in run) - 1 and run[0].start + 1 < e.end for run in runs) for e in out)
    if heard:
        warnings.append(("EDITOR_OTHER_VOICE_AUDIBLE", f"{heard} left-out entries of {ctx.source_id!r} overlap the creator's "
                         "own lines and can be heard there"))
    return runs


def _creator_only(b, r: _Range, ctx: SourceContext, decisions, warnings) -> list[_Range]:
    """A range of the brief without the lines that are not known to be the creator's."""
    if r.opener or not r.entries or all(_is_creator(e, _moments(b, ctx)) for e in r.entries):
        return [r]
    return [replace(r, start=run[0].start, end=max(e.end for e in run), entries=tuple(run))
            for run in _creator_runs(b, r.entries, ctx, decisions, warnings)]


def _forced_opener(b, ranges, sources, spoken, contexts, decisions):
    hook = next((h for h in b["hooks"] if h["kind"] == "existing_moment" and h["moment_ids"]), None)
    if hook is None:
        return None, "the brief has no hook grounded in existing footage"
    m = next(m for m in b["moments"] if m["moment_id"] == hook["moment_ids"][0])
    ref = m["ref"]
    if not hook["promise_delivered_by"]:
        return None, "nothing in the video is known to deliver on the hook"
    if ref["source_id"] not in contexts:
        return None, "the hook's footage is not part of the chosen story"
    r = _range(ref, hook["hook_id"], True, sources, spoken, contexts[ref["source_id"]], _creator_ids(b))
    if not any(x.source_id == r.source_id and x.start <= r.start and r.end <= x.end for x in ranges):
        return None, "the chosen story does not return to the hook's footage"
    if ranges and ranges[0].source_id == r.source_id and ranges[0].start == r.start:
        return None, "the video already starts with that moment"
    r = _whole_moment(b, r, contexts[r.source_id], decisions)
    return r, "its setup or reaction cannot be shown with it"


def _whole_moment(b, r: _Range, ctx: SourceContext, decisions) -> _Range | None:
    """A cold open shows the complete moment: a joke with its setup, a joke or reveal with the reaction after it."""
    kinds = {m["kind"] for m, s in _moments(b, ctx) if s.touches(r.start, r.end)}
    if not r.entries or not kinds & {"humor_or_reaction", "reveal"}:
        return r
    es = list(r.entries)
    all_e = ctx.entries
    lo, hi = es[0].index, es[-1].index
    if "humor_or_reaction" in kinds and lo > 0 and ctx.seconds(all_e[lo].start - all_e[lo - 1].end) <= SETUP_S:
        lo -= 1
    if hi + 1 < len(all_e) and ctx.seconds(all_e[hi + 1].start - all_e[hi].end) <= REACTION_S:
        hi += 1
    whole = tuple(all_e[lo:hi + 1])
    foreign = [e for e in whole if not _is_creator(e, _moments(b, ctx))] or [
        m for m, s in _moments(b, ctx) if m["attribution"] != "creator" and s.touches(whole[0].start, whole[-1].end)]
    if foreign and len(whole) > len(es):
        decisions.add("cold_open", "skipped", "the moment only works with its setup or reaction, and that part is not known to "
                      "be the creator speaking; the moment stays at its place in the video", (), 0.8, source_id=r.source_id,
                      source_in=r.start, source_out=r.end, brief_item_id=r.section_id)
        return None
    return replace(r, start=whole[0].start, end=max(e.end for e in whole), entries=whole)


# ----------------------------------------------------------------------------- evidence checks

def _check_words(b, ranges, spoken, contexts) -> None:
    """The brief must describe this transcript: every excerpt it quotes in the used ranges has to be there."""
    for m in b["moments"]:
        sid = m["ref"]["source_id"]
        if sid not in contexts or not spoken.get(sid):
            continue
        rate = contexts[sid].rate
        a, z = to_frame(m["ref"]["start_s"], rate, "floor"), to_frame(m["ref"]["end_s"], rate, "ceil")
        if not any(r.source_id == sid and r.start < z and a < r.end for r in ranges):
            continue
        if not _fits(spoken[sid], a, min(z, contexts[sid].duration)):
            raise Refusal(("EDITOR_TRANSCRIPT_MISMATCH", f"moment {m['moment_id']} does not start and end with entries of this "
                           "transcript; the brief was made from another version of it. Make a new brief"))
        said = norm(" ".join(e.text for e in spoken[sid] if e.start < z and a < e.end))
        if norm(m["excerpt"]) not in said:
            raise Refusal(("EDITOR_TRANSCRIPT_MISMATCH", f"moment {m['moment_id']} quotes words that are not at its place in the "
                           "transcript; the brief was made from another transcript version. Make a new brief"))


def _check_speakers(b, ranges, contexts) -> None:
    """A range whose moments or labels name another speaker is refused. Lines without any label are left out later
    (`_creator_only`); nothing is ever relabelled as the creator's."""
    problems = []
    for sid, ctx in contexts.items():
        for r in (r for r in ranges if r.source_id == sid):
            inside = [(m, s) for m, s in _moments(b, ctx) if s.touches(r.start + 1, r.end - 1)]
            bad = [f"{m['moment_id']} ({m['attribution']})" for m, _ in inside if m["attribution"] != "creator"]
            bad += [f"transcript entry {e.index} ({e.speaker})" for e in r.entries if e.speaker not in (None, "creator")]
            if bad or not inside:
                problems.append(f"section {r.section_id!r}: {', '.join(bad) or 'no moment says who speaks'}")
    if problems:
        raise Refusal(("EDITOR_SPEAKER_NOT_CREATOR", "speech that is not known to be the creator's cannot be used as dialogue: "
                       + "; ".join(dict.fromkeys(problems)) + ". Needed: speaker labels confirmed by a person, and a brief made "
                       "with them (creator_speakers), or a brief whose ranges leave this speech out"))


# ----------------------------------------------------------------------------- layout helpers

def _with_handles(ctx: SourceContext, r: _Range, cfg: EditorConfig) -> tuple[int, int]:
    """Room around the first and last word: a few frames, more next to a protected moment. Never more than half of the
    gap to the neighbouring words, so two ranges cannot show the same frames twice."""
    if not r.entries:
        return r.start, r.end
    first, last = r.entries[0], r.entries[-1]

    def room(e: Entry, free: int) -> int:
        hold = cfg.protected_hold_s if ctx.protection(e.start, e.end) else cfg.word_handle_s
        return max(0, min(ctx.count(hold), free // 2))
    before = max((e.end for e in ctx.entries if e.index < first.index), default=0)
    after = min((e.start for e in ctx.entries if e.index > last.index), default=None)
    return (r.start - room(first, r.start - before),
            r.end + room(last, (after if after is not None else ctx.duration) - r.end))


def _suggest_context(ctx: SourceContext, r: _Range, suggestions: Log) -> None:
    """A joke at the edge of a range may have lost its setup or reaction; that is the brief's decision to revisit."""
    if not r.entries:
        return
    for e, other, limit, what in ((r.entries[0], r.entries[0].index - 1, SETUP_S, "setup"),
                                  (r.entries[-1], r.entries[-1].index + 1, REACTION_S, "reaction")):
        guard = ctx.protection(e.start, e.end)
        if guard is None or not 0 <= other < len(ctx.entries):
            continue
        o = ctx.entries[other]
        gap = ctx.seconds(max(0, e.start - o.end if what == "setup" else o.start - e.end))
        if gap <= limit:
            suggestions.add("context", "suggested", f"the line next to {guard.why} is outside the chosen range and may be its "
                            f"{what}", (f"{float(gap):.2f} s away",), 0.4, source_id=r.source_id, source_in=o.start,
                            source_out=o.end, brief_item_id=r.section_id)


def _why(section: dict | None, r: _Range) -> str:
    if r.sections is not None:
        return "full coverage: everything the creator is known to say, in recording order"
    if section is None:
        return "cold open asked for in the configuration: the brief's grounded hook, shown complete and untouched"
    text = section["position_rationale"] or section["purpose"]
    return f"cold open from the brief's arc, shown complete and untouched: {text}" if r.opener else f"brief section: {text}"


def _explains(b, ctx, e) -> bool:
    return any(m["kind"] == "explanation" and s.touches(e.start, e.end) for m, s in _moments(b, ctx))


def _timeline(inventory, sources: dict[str, SourceEntry], plan_id) -> tuple[TimelineSettings, frames.FrameRate]:
    t = inventory.get("timeline") or {}
    default = next((s for s in sources.values() if s.has_video), next(iter(sources.values()))).frame_rate
    rate = Rate(t["frame_rate"]["num"], t["frame_rate"].get("den", 1)) if "frame_rate" in t else default
    return (TimelineSettings(t.get("name", plan_id), rate, t.get("width", 1920), t.get("height", 1080),
                             t.get("start_timecode", "01:00:00:00")), frames.to_rate(rate))


def _stats(ranges, placed, spoken, contexts, total, tl, decisions, removed) -> dict[str, float]:
    """Seconds of speech (transcript entries) and silence. The cold open repeats footage and is counted apart."""
    def speech(items) -> Fraction:
        return sum((contexts[sid].seconds(e.end - e.start) for sid, e in items), Fraction(0))
    chosen = {(r.source_id, e) for r in ranges if not r.opener for e in r.entries}
    opener = {r.section_id for r in ranges if r.opener}
    kept = {(p.source_id, p.entry) for p in placed if p.section_id not in opener}
    tight = [d for d in decisions.items if d.kind == "pause" and d.action == "tightened"]
    everything = {(sid, e) for sid in contexts for e in spoken.get(sid, ())}
    out = {"total_duration_s": Fraction(total) / tl.value, "speech_chosen_s": speech(chosen),
           "speech_kept_s": speech(kept), "speech_removed_s": speech(chosen - kept),
           "speech_left_out_s": speech(everything - chosen),
           "speech_repeated_in_cold_open_s": speech({(p.source_id, p.entry) for p in placed if p.section_id in opener}),
           "silence_tightened_s": sum((contexts[d.source_id].seconds(d.source_out - d.source_in) for d in tight), Fraction(0)),
           "time_removed_s": removed}
    return {k: round(float(v), 3) for k, v in out.items()}
