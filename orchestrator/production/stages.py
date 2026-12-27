"""One handler per project stage (WORKFLOW.md). A handler returns the files it made, or raises NeedsInput / StageFailed.

Handlers connect packages; the rules live in those packages. Every handler reads its inputs from the project folder, so it gives
the same result after a crash or in a new session. Nothing here edits a transcript, invents speech or changes an original.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import re
import shutil
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from creator_state import ingest, util
from media_analysis import pipeline as analysis

from . import material as M
from .context import Context, StageResult
from .errors import NeedsInput, StageFailed

BRIEF, RESEARCH = "analysis/story_brief.json", "research/research_packet.json"
MOMENTS = "analysis/moments-to-mark.json"
DRAFT, NEEDS = "edit_plans/draft-plan.json", "edit_plans/asset_needs.json"
MANIFEST, PLAN, FINAL_PLAN = "assets/asset_manifest.json", "edit_plans/plan-v1.json", "edit_plans/plan-final.json"
QC_REVIEW, QC_FINAL = "qc/review_qc.json", "qc/final_qc.json"
LONG_FORM, CANDIDATE = "final_exports/long_form.mp4", "review_renders/final-candidate.mp4"
SHORTS_INDEX = "short_form/shorts.json"
RESERVE_BYTES = 1_000_000_000
BYTES_PER_PIXEL_SECOND = 1.0  # about twice the largest rate seen (0.5 for a 1080p test recording)
NAMED = 40                    # unused lines named one by one in the report
READING, COVERAGE = "research/reading.json", "analysis/outline_coverage.json"
MOMENTS_WRITTEN = "analysis/moments-written.json"      # the checksum of the file as the pipeline wrote it
SIGNALS, SIGNALS_TEXT = "analysis/story_signals.json", "analysis/story_signals.md"
PLATFORM_CHECKS = "platform_checks.json"
FRAMING = "analysis/framing.json"
PACKAGE, BRIEFING, POINTS, SOURCES_TEXT = "research/package.json", "research/package.md", "research/talking_points.md", "research/sources.txt"
LIBRARY_INDEX, MAX_OFFERS = "index.json", 8
APPROVAL_SETTLES = ("UNVERIFIED", "WATERMARK_UNCHECKED", "ATTESTATION_STALE")     # what the approval by a person puts right
NOTES, NOTES_TEXT = "analysis/reference_notes.json", "analysis/reference_notes.md"
COSTS, COSTS_TEXT = "costs/summary.json", "costs/summary.txt"


# ------------------------------------------------------------------------------------------------------------ helpers
def _plan_from(ctx: Context, rel: str):
    from edit_plan import EditPlan
    return EditPlan.from_dict(ctx.read_json(rel))


def _brief(ctx: Context):
    from creative_director import CreativeDirector
    data = ctx.read_json(BRIEF)
    return CreativeDirector.load(json.dumps(data), _material(ctx)).brief


def _material(ctx: Context):
    from creative_director import inputs as I
    cfg = ctx.cfg
    kw = {}
    if cfg.central_idea or cfg.audience or cfg.audience_promise:
        kw["judgement"] = I.Judgement(cfg.central_idea, cfg.audience, cfg.audience_promise, annotator=cfg.judged_by)
    if cfg.annotations:
        try:
            rows = json.loads(Path(cfg.annotations).read_text(encoding="utf-8-sig"))
            pool = M.dialogue_items(ctx.project, cfg)[0]
            names = {key: i["id"] for key in {r["source_id"] for r in rows if r["kind"]} if (i := M.pick(pool, key, "annotations"))}
            strange = {r["source_id"] for r in rows if r["kind"]} - set(names)
            if strange:
                raise NeedsInput("ANNOTATIONS_INVALID", f"marks for unknown recordings: {', '.join(sorted(map(str, strange)))}",
                                 "use the source_id values of " + MOMENTS)
            kw["annotations"] = [I.Annotation(**{k: v for k, v in r.items() if k not in ("text", "rule_confidence")} |
                                              {"source_id": names[r["source_id"]]} |
                                              ({"confidence": r["rule_confidence"]} if "rule_confidence" in r and str(r["annotator"]).startswith("model:") else {}))
                                 for r in rows if r["kind"]]
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise NeedsInput("ANNOTATIONS_INVALID", f"{type(exc).__name__}: {exc}", "correct the annotations file") from exc
    return I.Material.build(M.segments(ctx.project, cfg), creator_speakers=["creator"], project_id=ctx.dir.name, **kw)


def _asset_sources(ctx: Context) -> list:
    from asset_sources import manifest_to_sources
    return manifest_to_sources(ctx.read_json(MANIFEST))


def _preferred(ctx: Context, settings: dict) -> dict:
    """The settings with what the creator said about earlier videos. What is set for this project is never changed."""
    if not ctx.cfg.preferences:
        return settings
    from creator_preferences import PreferenceError, Store, apply, preferences
    from creator_preferences.learn import ASPECTS
    if not Path(ctx.cfg.preferences).is_dir():
        raise NeedsInput("PREFERENCES_MISSING", "preferences is not a folder", "correct preferences in production.json, or set it to null")
    try:
        found = preferences(Store(ctx.cfg.preferences).valid(), ctx.dir.name)
    except PreferenceError as exc:
        raise NeedsInput("PREFERENCES_DAMAGED", str(exc), "correct the file named above, or set preferences=null") from exc
    fixed = ["editor.captions"] if ctx.cfg.captions is not None else []
    found = [p for p in found if p.aspect not in ASPECTS or ASPECTS[p.aspect].target in settings]      # the others belong to another stage
    out, changes, left = apply(found, settings, fixed)
    for target in settings:
        ctx.write_json(f"edit_plans/preferences-{target}.json", {
            "changes": [dataclasses.asdict(c) for c in changes if c.target == target], "left_alone": left})
    return out


def _build_edit(ctx: Context, assets, plan_id: str):
    from editor import EditorConfig, build_edit
    inv = M.inventory(ctx.project, ctx.cfg)
    # Neither word rules nor a program's suggestions may decide what the creator said is worth keeping: without a mark that a
    # person has made or confirmed, everything stays.
    brief = _brief(ctx)
    marked = any(m.detected_by.startswith("annotation:human:") for m in brief.moments)
    config = EditorConfig(coverage="brief" if marked else "full", **_preferred(ctx, {"editor": {"captions": bool(ctx.cfg.captions)}})["editor"])
    res = build_edit(brief, inv, M.frame_transcript(ctx.project, ctx.cfg, inv), audio=M.quiet_gaps(ctx.project, ctx.cfg),
                     assets=assets, config=config, backend=ctx.cfg.backend, plan_id=plan_id, project_slug=ctx.dir.name)
    if res.plan is None or not res.report.ok:
        raise StageFailed("EDIT_PLAN_INVALID", "the editor could not make a valid plan",
                          [f"{i.code} {i.path}: {i.message}" for i in res.report.issues if i.severity == "error"])
    return res


def _transcript(ctx: Context) -> dict:
    return M.frame_transcript(ctx.project, ctx.cfg, M.inventory(ctx.project, ctx.cfg))


def _roots(ctx: Context) -> tuple[str, ...]:
    return tuple(str(ctx.dir / d) for d in ("review_renders", "final_exports", "short_form"))


# ------------------------------------------------------------------------------------------------------------- stages
def ingest_stage(ctx: Context) -> StageResult:
    raise NeedsInput("NOT_INGESTED", "footage has not been catalogued yet", "python -B -m production start <folder>")


def _transcriber(ctx: Context):
    if ctx.services.transcriber is not None:
        return ctx.services.transcriber
    from transcription_engines import EngineError, ExternalProvider, FfmpegWhisperProvider, choose, load_engine_file
    try:
        engines = [ExternalProvider(load_engine_file(f)) for f in ctx.cfg.speech_engines]
        if ctx.cfg.whisper_model:
            engines.append(FfmpegWhisperProvider(ctx.cfg.whisper_model, language=ctx.cfg.language or "auto"))
        if not engines:
            return None
        engine, passed = choose(engines, ctx.cfg.language)
    except EngineError as exc:
        raise NeedsInput("NO_SPEECH_ENGINE", str(exc), "correct speech_engines or whisper_model in production.json, "
                         "or give a finished transcript in transcripts") from exc
    for why in passed:
        ctx.warn(f"speech engine passed over, {engine.name} is used instead: {why}")
    return engine


def _heard(ctx: Context) -> dict:
    return ctx.read_json(M.HEARD) if (ctx.dir / M.HEARD).exists() else {}


def _transcribe(ctx: Context, item: dict, engine, file: str | None) -> str:
    """The transcript of this recording. Every time it is used, everything that makes its words doubtful is said again."""
    t = _find_transcript(ctx, item, engine, file)
    p, name = t.provenance, M.label(item)
    if p.kind == "synthetic_fixture":
        ctx.warn(f"transcript of {name}: speech engine {p.engine} is a stand-in: its words were not recognised from the recording")
    if "warning(s)" in p.notes:
        ctx.warn(f"transcript of {name}: {p.notes}")
    for w in _heard(ctx).get(t.transcript_id, ()):
        ctx.warn(f"speech recognition of {name}: {json.dumps(w, ensure_ascii=False)}")
    return t.transcript_id


def _find_transcript(ctx: Context, item: dict, engine, file: str | None):
    """The transcript to use for this recording. A saved transcript of the same file, or of the same engine version
    (which names model and settings), is used again: recognition is slow and its result is write-once."""
    from media_analysis.transcription import load_transcript, save_transcript
    folder = analysis.workspace(ctx.project) / "transcripts"
    saved = [load_transcript(p) for p in sorted(folder.glob(f"{item['id']}.*.transcript.json"))]
    if file:
        from transcription_engines import EngineError, import_transcript
        try:
            t = import_transcript(file, item["id"], duration_s=(item["container"] or {}).get("duration_seconds"),
                                  language=ctx.cfg.language)
        except EngineError as exc:
            raise NeedsInput("TRANSCRIPT_INVALID", f"transcript of {M.label(item)}: {exc}", "correct the file, or name another one in transcripts") from exc
        if not any(x.transcript_id == t.transcript_id and x.segments == t.segments for x in saved):
            ctx.op(f"import-transcript:{t.transcript_id}", f"import a transcript for {M.label(item)}",
                   lambda: save_transcript(folder, t))
        return t
    provider = engine()
    if provider is None:
        if saved:
            return max(saved, key=lambda t: t.provenance.created_at)
        raise NeedsInput("NO_TRANSCRIPT", f"{M.label(item)} has no transcript and no speech engine is configured",
                         "set speech_engines (engine files), whisper_model (a local model file) or transcripts (an SRT, VTT or JSON file) in production.json")
    for t in saved:
        p = t.provenance
        if (p.engine, p.version, t.requested_language) == (provider.name, provider.version, ctx.cfg.language):
            return t
    t = analysis.transcribe(ctx.project, item["id"], provider, language=ctx.cfg.language)["transcript"]
    ctx.write_json(M.HEARD, {**_heard(ctx), t.transcript_id: list((getattr(provider, "last_run", None) or {}).get("warnings", ()))})
    return t


def understand(ctx: Context) -> StageResult:
    """Original check, analysis copy, quiet gaps, shot boundaries, transcript, speaker attribution, evidence index."""
    from media_analysis.scene_detection import FfmpegSceneDetector
    chosen, notes = M.dialogue_items(ctx.project, ctx.cfg)
    files = M.transcript_files(ctx.project, ctx.cfg)
    for n in notes:
        ctx.warn(n)
    used, engine = {}, lru_cache(None)(lambda: _transcriber(ctx))      # chosen once, and only when a recording needs it
    for item in chosen:
        analysis.analyze_audio(ctx.project, item["id"])
        if item["video"]:
            analysis.detect_scenes(ctx.project, item["id"], FfmpegSceneDetector())
        used[item["id"]] = _transcribe(ctx, item, engine, files.get(item["id"]))
    ctx.write_json(M.CHOICE, used)
    segs = M.segments(ctx.project, ctx.cfg)
    if not segs:
        raise NeedsInput("NO_SPEECH_FOUND", "the transcript is empty", "check the recording's sound and the language setting")
    if not any(s["speaker"] == "creator" for s in segs):
        raise NeedsInput("SPEAKER_UNKNOWN", "nobody has said who speaks in this footage, so nothing may be used as the creator's words",
                         f"python -B -m production attribute {ctx.dir.name} --all --by human:<name>")
    lost, called = [s for s in segs if s["speaker"] != "creator"], {i["id"]: M.label(i) for i in chosen}
    unknown = sum(s["speaker"] is None for s in segs)
    if lost:
        ctx.warn(f"{len(lost)} of {len(segs)} transcript segments will not be used as dialogue"
                 + (f"; the first {NAMED} are named here, all are in analysis/content_map.json" if len(lost) > NAMED else ""))
    for s in lost[:NAMED]:
        ctx.warn(f"not used, {called[s['source_id']]} {s['start_s']:.1f}-{s['end_s']:.1f} s, \"{s['text']}\": {s.get('not_used_because', 'somebody else speaks here, as a person has stated')}")
    for s in segs:
        if "cut_off_s" in s:
            ctx.warn(f"{called[s['source_id']]}: the last {s['cut_off_s']:.2f} s of \"{s['text']}\" are not in the video, because the picture ends first")
    raw = sum(s["verification"] != "reviewed" for s in segs)
    if raw:
        ctx.warn(f"{raw} of {len(segs)} transcript segments were not reviewed by a person; captions may quote recognition errors")
    ids = [i["id"] for i in chosen]
    analysis.build_moment_index(ctx.project, ids)
    analysis.evaluate_eligibility(ctx.project, ids)
    analysis.prepare_dna_handoff(ctx.project, media_ids=ids)
    ctx.write_json("analysis/content_map.json", {
        "segments": segs, "notes": ctx.notes, "sources": [{"id": i["id"], "name": M.label(i)} for i in chosen]})
    return StageResult((*analysis.outputs(ctx.project), "analysis/content_map.json", M.CHOICE),
                       f"{len(chosen)} recording(s), {len(segs)} transcript segments, {len(segs) - unknown} with a known speaker, "
                       f"{len(segs) - raw} reviewed")


def research_package(folder: Path) -> tuple[dict, dict]:
    """(the finished package in `folder`, the files a project gets from it), or a question. The package is checked against its stored pages, and
    everything else is made again from what was checked, so a report or packet that somebody changed in the folder cannot come in."""
    from research_package import check
    from research_package.handover import source_list
    from research_package.markdown import points_markdown, to_markdown
    from source_reading import build_report, to_packet
    from source_reading.reading import Reading, SourceState
    from source_reading.report import to_markdown as report_markdown
    from source_reading.statements import Difference, Statement
    how = "build the package again (python -B -m research_package build), or continue without research: research_package=null research_topic=null"
    try:
        package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NeedsInput("RESEARCH_PACKAGE_MISSING", f"there is no finished research package in {folder.name} ({type(exc).__name__})",
                         "after moving the folder set both research_package=<folder> and outline=<folder>/outline.json; or " + how) from exc
    problems = check(package, folder)
    if problems:
        raise NeedsInput("RESEARCH_PACKAGE_DAMAGED", "the research package does not agree with its own pages: " + "; ".join(f"{p.code} {p.where}: {p.message}" for p in problems[:5]), how)
    if not package["claims"]:
        raise NeedsInput("RESEARCH_PACKAGE_EMPTY", "this package has no quote: nothing was found, or no page could be read", how)
    try:
        r, found = (json.loads((folder / "research" / name).read_text(encoding="utf-8")) for name in ("reading.json", "search.json"))
        made = dt.datetime.fromisoformat(package["made_at"]).date()
        report = build_report(r, folder / "research/pages", found=found["report"], today=made)
        if report["quotes_left_out"]:
            raise ValueError(f"{len(report['quotes_left_out'])} quote(s) are not on their pages")
        reading = Reading(r["topic"], tuple(r["questions"]), tuple(SourceState(**{**s, "authors": tuple(s["authors"])}) for s in r["sources"]),
                          tuple(Statement(**{**s, "questions": tuple(s["questions"])}) for s in r["statements"]), tuple(Difference(**d) for d in r["differences"]), tuple(r["unanswered"]))
        packet = to_packet(reading, audience=package["choice"]["audience"], language=package["language"], today=made)
        texts = {"research/report.md": report_markdown(report), BRIEFING: to_markdown(package), POINTS: points_markdown(package), SOURCES_TEXT: source_list(package)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NeedsInput("RESEARCH_PACKAGE_DAMAGED", f"the files of the research package cannot be used ({type(exc).__name__}: {exc})", how) from exc
    return package, {RESEARCH: packet, READING: r, "research/report.json": report, PACKAGE: package, **texts}


def _take_over(ctx: Context) -> StageResult:
    """The research a person has already built, read and chosen from; nothing is searched."""
    folder = Path(ctx.cfg.research_package)
    package, files = research_package(folder)
    for rel, content in files.items():
        if isinstance(content, str):
            util.atomic_write_text(ctx.path(rel), content)
        else:
            ctx.write_json(rel, content)
    shutil.copytree(folder / "research/pages", ctx.dir / "research/pages", dirs_exist_ok=True)
    if ctx.cfg.research_topic != package["settings"].get("research_topic"):
        ctx.warn("research_topic differs from that of the research package; the package was taken over as it is and nothing was searched for the other one")
    renew = package["freshness"]["renew_on"]
    if renew < dt.date.today().isoformat():
        ctx.warn(f"the research package was to be renewed on {renew}: what it says may be out of date")
    if list(ctx.cfg.research_questions) != [q["text"] for q in package["questions"]]:
        ctx.warn("research_questions differ from those of the research package; the package was taken over as it is and nothing was searched for the others")
    for x in package["conflicts"]:
        if x["close"]:
            ctx.warn(f"sources differ: read both before saying either ({' / '.join(s['quote'][:80] for s in x['sides'])})")
    answered = {q for c in package["claims"] for q in c["key_for"]}
    for q in package["questions"]:
        if q["id"] not in answered:
            ctx.warn(f"no source that was read answers: {q['text']}")
    return StageResult(tuple(files), f"research package of {package['choice']['chosen_by']} taken over: {len(package['claims'])} quote(s) from "
                       f"{len({c['source'] for c in package['claims']})} source(s); nobody has checked them")


def research(ctx: Context) -> StageResult:
    if ctx.cfg.research_package:
        return _take_over(ctx)
    if not ctx.cfg.research_topic:
        return StageResult(summary="no research topic was set for this project", skipped=True)
    from research_providers import InputRejected, build_packet
    try:
        packet, report = ctx.op("research", "search public sources", lambda: build_packet(
            ctx.cfg.research_topic, questions=ctx.cfg.research_questions, transport=ctx.services.research_transport,
            audience=ctx.cfg.audience or "", cache_dir=ctx.path("research/cache/x").parent, forms=ctx.cfg.research_forms,
            also=ctx.cfg.research_also, searxng=ctx.cfg.research_search))
    except InputRejected as exc:
        raise NeedsInput("RESEARCH_SETTINGS", str(exc), "correct the research settings in production.json") from exc
    ctx.write_json(RESEARCH, packet)
    ctx.write_json("research/research_report.json", report.to_dict())
    if report.status == "failed":
        raise NeedsInput("RESEARCH_UNAVAILABLE", "no source could be searched",
                         "run again when the network works, or continue without research: set research_topic=null")
    if report.status != "ok":
        ctx.warn(f"research is {report.status}: {len(report.failures)} search(es) failed")
    from source_reading import Web, build_report, read_sources, save_report, to_packet
    from source_reading.reading import READ
    web = ctx.services.source_web() if ctx.services.source_web else Web()
    reading = ctx.op("read-sources", "open the sources that were found", lambda: read_sources(
        report.to_dict()["sources"], ctx.cfg.research_questions, ctx.path("research/pages/x").parent, topic=ctx.cfg.research_topic, web=web),
        lambda r: f"{len(r.statements)} quote(s)")
    ctx.write_json(READING, reading.to_dict())
    save_report(build_report(reading, ctx.dir / "research/pages", found=report.to_dict()), ctx.dir / "research")
    if reading.statements:                       # otherwise the packet of what was found stays: titles, no facts
        ctx.write_json(RESEARCH, to_packet(reading, audience=ctx.cfg.audience or "", language=ctx.cfg.language or "hr"))
    if reading.differences:
        ctx.warn(f"sources differ in {len(reading.differences)} place(s): read both before saying either ({READING})")
    for q in reading.unanswered:
        ctx.warn(f"no source that was read answers: {q}")
    read = sum(s.state == READ for s in reading.sources)
    return StageResult((RESEARCH, "research/research_report.json", READING, "research/report.json", "research/report.md"),
                       f"{len(report.sources)} source(s) found, {read} read, {len(reading.statements)} quote(s) taken; nobody has checked them")


def _compare_outline(ctx: Context) -> None:
    """What was planned before filming against what was said. It informs; it never changes the edit."""
    if not ctx.cfg.outline:
        return
    from outline import Outline, OutlineError, compare_with_transcript
    try:
        o = Outline.from_dict(json.loads(Path(ctx.cfg.outline).read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:           # OutlineError is a ValueError
        raise NeedsInput("OUTLINE_INVALID", f"{type(exc).__name__}: {exc}", "correct the outline file, or set outline=null") from exc
    rows = compare_with_transcript(o, M.segments(ctx.project, ctx.cfg))
    ctx.write_json(COVERAGE, rows)
    for r in rows:
        if r["state"] == "missing":
            ctx.warn(f"planned but not found in the recording: {r['question']}")


def _pace(plan) -> dict:
    """Changes of picture in a plan. Where a recording simply runs on across two segments, nobody sees a change.
    A cut below a picture that covers it is still counted (the draft has no such pictures)."""
    from edit_plan import frames
    tl = frames.to_rate(plan.timeline.frame_rate)
    rates = {s.source_id: frames.to_rate(s.frame_rate) for s in plan.sources}
    shown = sorted((s for s in plan.segments if s.source_id and s.media != "audio"), key=lambda s: s.record_in)
    spans = [(s, s.record_in, s.record_in + frames.timeline_duration(frames.source_length(s), rates[s.source_id], tl)) for s in shown]
    if not spans:
        return {"seconds": 0.0, "changes": 0, "per_minute": None}
    begin, end = min(a for _, a, _ in spans), max(b for _, _, b in spans)
    at = {x for _, a, b in spans for x in (a, b)} - {begin, end}
    for s, _, b in spans:
        for t, a, _ in spans:
            if a == b and (t.track_id, t.source_id, t.transform) == (s.track_id, s.source_id, s.transform) and frames.half_open(t)[0] == frames.half_open(s)[1]:
                at.discard(a)
    seconds = float((end - begin) / tl.value)
    return {"seconds": round(seconds, 2), "changes": len(at), "per_minute": round(len(at) * 60 / seconds, 2)}


def _reference_notes(ctx: Context, plan) -> None:
    """What measured reference videos suggest, beside the draft. It informs; it never changes the edit."""
    if not ctx.cfg.references:
        return
    from reference_analysis.record import Store, guide
    folder = Path(ctx.cfg.references)
    if not folder.is_dir():
        raise NeedsInput("REFERENCES_MISSING", "references is not a folder", "correct it, or set references=null")
    records, damaged = Store(folder).all()
    if damaged:
        ctx.warn(f"{len(damaged)} reference record(s) cannot be read and were left out: {'; '.join(damaged)[:300]}")
    about, usable = " ".join(filter(None, (ctx.cfg.research_topic, ctx.cfg.central_idea))), []
    for r in records:
        try:
            guide([r], words=about)
            usable.append(r)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            ctx.warn(f"a reference record is damaged and was left out: {type(exc).__name__} in {str(r.get('id'))[:40]}")
    records, g = usable, guide(usable, words=about)
    plain = lambda t: " ".join(str(t).split())[:400]           # a record's text stays one line of the list  # noqa: E731
    if not g["principles"]:
        ctx.warn("the folder in references holds no measured reference video, so there are no notes from it")
    pace, seen = _pace(plan), g["measured_ranges"].get("cuts_per_minute")
    ctx.write_json(NOTES, {"references_read": len(records), "damaged": damaged, "draft_pace": pace, **g})
    lines = ["# What reference videos suggest", "", g["caution"], "Nothing here was applied to the edit.", ""]
    if seen and pace["per_minute"] is not None:
        lines += [f"The draft changes the picture {pace['per_minute']:g} times per minute. In {seen['references']} measured video(s) it is {seen['from']:g} to {seen['to']:g}, "
                  f"the middle one {seen['median']:g}. The draft has no pictures from outside yet, and a faster cut is not a better one.", ""]
    for p in g["principles"]:
        e, n = p["examples"][0], len(set(p["references"]))
        lines += [f"- **{plain(', '.join(p['tags']))}**: {plain(e['text'])}", f"  Why: {plain(e['because'])} From {n} video(s), for example {e['reference']} <{plain(e['url'])}>."]
    ctx.path(NOTES_TEXT).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _signals(ctx: Context) -> list[dict]:
    """What word rules notice in the transcript, and the file in which a person says which moments matter: the likely ones are filled in."""
    from story_signals import analyse, suggest_marks, to_markdown
    s = analyse(M.segments(ctx.project, ctx.cfg), gaps=M.quiet_gaps(ctx.project, ctx.cfg))
    ctx.write_json(SIGNALS, s.to_dict())
    ctx.path(SIGNALS_TEXT).write_text(to_markdown(s), encoding="utf-8")
    # A person who confirms a suggestion only changes the annotator; the mark must then weigh as much as one made by hand.
    rows = [r | {"confidence": 0.9, "rule_confidence": r["confidence"]} if r["kind"] else r for r in suggest_marks(s, all_lines=True)]
    if _by_a_person(ctx):
        ctx.warn(f"{MOMENTS} was changed by a person and is left as it is")
    else:
        ctx.write_json(MOMENTS, rows)
        ctx.write_json(MOMENTS_WRITTEN, {"sha256": hashlib.sha256((ctx.dir / MOMENTS).read_bytes()).hexdigest()})
    return rows


def _by_a_person(ctx: Context) -> bool:
    """Whether the file of moments is anything else than what the pipeline last wrote. When that is not known, any mark in it counts."""
    try:
        there = (ctx.dir / MOMENTS).read_bytes()
    except FileNotFoundError:
        return False
    try:
        return ctx.read_json(MOMENTS_WRITTEN)["sha256"] != hashlib.sha256(there).hexdigest()
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        return any(r["kind"] for r in json.loads(there.decode("utf-8-sig")))
    except (ValueError, KeyError, TypeError):
        return True


def creative_plan(ctx: Context) -> StageResult:
    from creative_director import CreativeDirector
    from creative_director.director import BriefInvalid
    from creative_director.inputs import CreatorProfileView, ResearchContext
    from creative_director.schema import MomentKind
    from creative_director.structure import DirectorConfig
    dna = None
    if ctx.cfg.dna_store:
        from creator_dna import DNAStore
        if not Path(ctx.cfg.dna_store).is_dir():
            raise NeedsInput("DNA_STORE_MISSING", "dna_store is not a folder", "correct dna_store in production.json")
        dna = CreatorProfileView.from_export(DNAStore(ctx.cfg.dna_store).export())
    packet = ResearchContext.from_packet(ctx.read_json(RESEARCH)) if (ctx.dir / RESEARCH).exists() and (ctx.cfg.research_topic or ctx.cfg.research_package) else None
    kw = {"mode": "both", "dna": dna, "research": packet, "brief_id": f"{ctx.dir.name}-brief"}
    try:
        brief = CreativeDirector().plan(_material(ctx), **kw)
    except BriefInvalid as exc:
        # Known defect in creative_director: a cold open whose moment also pays off a callback is refused by its own check.
        ctx.warn(f"the story was planned without a cold open, because the first attempt was inconsistent: {exc}")
        brief = CreativeDirector(DirectorConfig(cold_open_min_position=2.0)).plan(_material(ctx), **kw)
    ctx.write_json(BRIEF, brief.to_dict())
    _compare_outline(ctx)
    suggested = sum(r["kind"] is not None for r in _signals(ctx))
    refused = [i.text for i in brief.issues if i.kind == "input_rejected"]
    if refused:
        raise NeedsInput("MARKS_REFUSED", "; ".join(refused),
                         "correct the annotations file or the central idea; times must be those of a line in " + MOMENTS)
    blocking = [i.text for i in brief.issues if i.severity == "blocking"]
    if brief.status != "ok" or blocking:
        kinds = ", ".join(k.value for k in MomentKind)
        raise NeedsInput("STORY_NOT_PLANNABLE", "; ".join(blocking) or f"brief status {brief.status}",
                         f"say which moments matter: copy {MOMENTS} ({suggested} rows hold a suggestion of word rules; delete the kind where it is wrong), "
                         f"give the important rows a kind ({kinds}), a rationale and your name as annotator (human:<name>), and set annotations=<that file>")
    if not any(m.detected_by.startswith("annotation:human:") for m in brief.moments):
        ctx.warn(f"no person has marked which moments matter, so everything the creator said stays in the video. To let the edit choose: copy {MOMENTS}, "
                 "correct it, put human:<name> where you agree, and set annotations=<that file>")
    res = _build_edit(ctx, (), "draft")
    ctx.write_json(DRAFT, res.plan.to_dict())
    ctx.write_json(NEEDS, [n.to_dict() for n in res.asset_needs])
    _reference_notes(ctx, res.plan)
    return StageResult((BRIEF, DRAFT, NEEDS, SIGNALS, SIGNALS_TEXT), f"story arc {brief.recommended_arc_id}, {len(res.plan.segments)} segments in the "
                                             f"draft, {len(brief.short_concepts)} short ideas, {len(res.asset_needs)} asset needs")


def _words_said(tags, said: list[str]) -> tuple[list[str], int]:
    """The words of a library file that are said, and how often. Empty unless one phrase of several words or two different single
    words of at least four letters are said."""
    from editor.text import _stem, match_keywords, tokens
    hits, single, phrase, times = [], set(), False, 0
    for tag in tags:
        size = len(tokens(tag))
        if size == 0 or size == 1 and len(tag.strip()) < 4:
            continue
        at = [(text, first) for text in said if (first := match_keywords([tag], text)[2]) is not None]
        if at:
            hits.append(tag)
            times += len(at)
            phrase = phrase or size >= 2
            if size == 1:
                single |= {_stem(tokens(text)[first]) for text, first in at}          # two forms of one word are one word
    return (hits, times) if phrase or len(single) >= 2 else ([], 0)


def _library_offers(ctx: Context) -> list[dict]:
    """Approved pictures and clips of the library whose own words are said in the video, as extra needs. The needs of the editor come
    from single lines ("needs, time, opening") and miss a clip of a sunset in a talk about sunsets. One phrase of several words, or
    two different single words of at least four letters, must be said; the files whose words are said most often come first. The editor still decides where a picture may stand, and leaves it out where none fits."""
    from assets.library import AssetLibrary
    from assets.models import AssetError, Category
    from assets.rights import UseContext
    folder = Path(ctx.cfg.asset_library) if ctx.cfg.asset_library else None
    if folder is None or not (folder / LIBRARY_INDEX).is_file():
        return []
    try:
        library = AssetLibrary(folder)
        records = [r for r in library.all() if r.category in (Category.BROLL, Category.IMAGE) and library.cleared_for(r.asset_id, UseContext())]
    except (AssetError, OSError):
        return []                                             # resolve_needs opens the same library and says what is wrong with it
    said, out = [s["text"] for s in M.segments(ctx.project, ctx.cfg)], []
    for r in records:
        hits, times = _words_said(r.tags, said)
        if hits:
            out.append((-times, r.asset_id, {"need_id": f"library-{r.asset_id}", "kind": "b_roll", "description": "a file of the library whose words are said", "keywords": hits, "duration_frames": 1}))
    return [offer for *_, offer in sorted(out, key=lambda o: o[:2])[:MAX_OFFERS]]


def _warn_about_waiting_files(ctx: Context) -> None:
    """Names the pictures and clips of the library whose words are said but that may not be used yet, and what a person can do.
    It only reads: approving a file stays the act of a named person. A rejected file is not mentioned; somebody already said no."""
    from assets.library import AssetLibrary
    from assets.models import AssetError, Category, State
    from assets.rights import UseContext, evaluate_rights
    folder = Path(ctx.cfg.asset_library) if ctx.cfg.asset_library else None
    if folder is None or not (folder / LIBRARY_INDEX).is_file():
        return
    try:
        library = AssetLibrary(folder)
        waiting = [r for r in library.all() if r.state is State.QUARANTINED and r.category in (Category.BROLL, Category.IMAGE)]
    except (AssetError, OSError):
        return                                                # as in _library_offers: resolve_needs says what is wrong
    said, found = [s["text"] for s in M.segments(ctx.project, ctx.cfg)], []
    for r in waiting:
        hits, times = _words_said(r.tags, said)
        if hits:
            found.append((-times, r.asset_id, r, hits))
    found.sort(key=lambda f: f[:2])
    can_approve = False
    for _, asset_id, r, hits in found[:MAX_OFFERS]:
        more = [x.message for x in evaluate_rights(r, UseContext()).reasons if x.severity != "info" and x.code not in APPROVAL_SETTLES]
        if problem := library._file_problem(r):
            why = f"its file cannot be relied on ({problem})"
        elif library._held(r):
            why = f"it is on hold ({r.state_reason})"
        elif more:
            why = "it is not cleared, and more than a simple approval is needed: " + "; ".join(more)
        else:
            why, can_approve = "its rights facts changed after it was approved; it has to be approved again" if r.attestations else "nobody has approved it yet", True
        title = " ".join(re.sub(r"[^\w\s.,:;'&+-]", " ", r.title).split())[:80]        # a title from outside brings no link or picture into the report
        ctx.warn(f"NOT USED: library file {asset_id} (\"{title}\") fits what is said ({', '.join(hits[:5])}), but {why}")
    if len(found) > MAX_OFFERS:
        ctx.warn(f"NOT USED: {len(found) - MAX_OFFERS} more library file(s) fit what is said but are not approved")
    if can_approve:
        where = "" if folder.resolve() == Path(__file__).resolve().parents[2] / "Assets" / "library" else f' --assets "{folder.resolve().parent}"'
        how = f'python -m asset_hunt{where} approve <asset id> --by "<your name>" --note "<what you checked>" --no-watermark' if folder.name == "library" else "in the library it belongs to"
        ctx.warn(f"to use a file that waits only for approval: look at it and at its source page yourself; if both are right, approve it ({how}), then open the stage again: "
                 f'python -m creator_state reopen-stage {ctx.project.dir.name} asset_acquisition "file approved" (both from orchestrator/), and run the project')


def _one_file(folder: str, asset_id: str):
    from assets.library import AssetLibrary

    class OneFile(AssetLibrary):
        def all(self):
            return [r for r in super().all() if r.asset_id == asset_id]
    return OneFile(folder)


def asset_acquisition(ctx: Context) -> StageResult:
    from asset_sources import resolve_needs
    from asset_sources.manifest import build_manifest
    needs = ctx.read_json(NEEDS)
    c = ctx.cfg
    tl = ctx.read_json(DRAFT)["timeline"]
    providers = ctx.services.asset_providers
    if c.external_assets and not providers:
        from asset_sources import HttpsTransport, WikimediaCommonsProvider
        providers = (WikimediaCommonsProvider(HttpsTransport()),)
    offers = _library_offers(ctx)
    size = (1920, 1080) if tl["width"] >= tl["height"] else (1080, 1920)     # graphics are drawn large and fitted
    kw = {"workdir": ctx.path("assets/files/x").parent, "library": c.asset_library, "private_terms": c.private_terms, "size": size,
          "frame_rate": (tl["frame_rate"]["num"], tl["frame_rate"]["den"])}

    def resolve():
        """The offers come after the needs. Each is looked up in the library alone, where only its own file is shown: nothing about it
        may leave this computer, and another file with the same words may not take its place."""
        first = resolve_needs(needs, providers=providers, attestations=c.asset_attestations, allow_external=c.external_assets, **kw)
        parts, used = [first], {a["asset_id"] for a in first.manifest["assets"]}
        for o in offers:
            asset_id = o["need_id"].removeprefix("library-")
            if asset_id not in used:
                got = resolve_needs([o], **kw | {"library": _one_file(c.asset_library, asset_id)})
                if [a["asset_id"] for a in got.manifest["assets"]] == [asset_id]:
                    parts.append(got)
        return parts
    parts = ctx.op("resolve-needs", f"find or make {len(needs)} asset(s)", resolve)
    outcomes, assets, had = [o for p in parts for o in p.to_dict()["outcomes"]], [], set()
    for a in (a for p in parts for a in p.manifest["assets"]):
        if a["asset_id"] not in had:
            had.add(a["asset_id"])
            assets.append(a)
    ctx.write_json(MANIFEST, build_manifest(assets, size, kw["frame_rate"]))
    ctx.write_json("assets/need_outcomes.json", outcomes)
    met = {o["need_id"] for o in outcomes if o["status"] == "satisfied"}
    unmet = [n for n in needs if n["need_id"] not in met]
    extra = sum(o["need_id"] in met for o in offers)
    if unmet:
        ctx.warn(f"{len(unmet)} asset need(s) are not met; the edit works without them (assets/need_outcomes.json)")
    _warn_about_waiting_files(ctx)
    return StageResult((MANIFEST, "assets/need_outcomes.json"), f"{len(needs) - len(unmet)} of {len(needs)} asset needs met" + (f"; {extra} more file(s) of the library offered, because their words are said" if extra else ""))


def plan_validation(ctx: Context) -> StageResult:
    """The final candidate plan with the assets that were really found, checked against the real files."""
    analysis.originals(ctx.project, [i["id"] for i in M.dialogue_items(ctx.project, ctx.cfg)[0]], deep=True)
    res = _build_edit(ctx, _asset_sources(ctx), "plan-v1")
    ctx.write_json(PLAN, res.plan.to_dict())
    for i in res.report.issues:
        if i.severity == "warning" and i.code != "EDITOR_SPEECH_NOT_ATTRIBUTED":      # understand names every unused line with its reason
            ctx.warn(f"edit plan: {i.code}: {i.message}")
    ctx.write_json("edit_plans/edit_decisions.json", {k: v for k, v in res.to_dict().items() if k != "plan"})
    from edit_plan import plan_hash
    return StageResult((PLAN, "edit_plans/edit_decisions.json"),
                       f"valid for backend {ctx.cfg.backend}: {len(res.plan.segments)} segments, hash {plan_hash(res.plan)[:16]}")


def _version(ctx: Context, plan, round_no: int) -> str:
    """Names one build: the round, the plan, and the Resolve project and folder it goes to."""
    from edit_plan import plan_hash
    what = "\n".join((plan_hash(plan), str(ctx.cfg.resolve_project), str(ctx.cfg.resolve_output_dir)))
    return f"r{round_no}-{hashlib.sha256(what.encode()).hexdigest()[:8]}"


def _resolve_version(ctx: Context, plan, round_no: int):
    """The plan as it is built in Resolve: its own timeline, state folder and export file for every round and every content, so
    neither a revision nor a run after reopening a stage touches an earlier one."""
    from edit_plan import ExportTarget
    v = _version(ctx, plan, round_no)
    return replace(plan, timeline=replace(plan.timeline, name=f"{plan.timeline.name} {v}"),
                   exports=(ExportTarget("out", ctx.cfg.resolve_output_dir, f"{ctx.dir.name}-{v}"),))


def _resolve_args(ctx: Context, plan, round_no: int) -> tuple:
    if ctx.services.resolve_adapter is not None:
        adapter = ctx.services.resolve_adapter()
    else:
        from resolve_executor.errors import ExecutorError
        from resolve_executor.live import LiveResolveAdapter
        try:
            adapter = LiveResolveAdapter.connect()
        except ExecutorError as exc:
            raise NeedsInput("RESOLVE_NOT_REACHABLE", str(exc), "start DaVinci Resolve, open a project, choose Workspace > Scripts > "
                                                                "resolve_bridge, then run again") from exc
    return (_resolve_version(ctx, plan, round_no), adapter), {
        "project_name": ctx.cfg.resolve_project, "state_dir": str(ctx.path(f"resolve/{_version(ctx, plan, round_no)}/x").parent),
        "media_roots": sorted({str(Path(s.path).parent) for s in plan.sources}), "output_roots": [ctx.cfg.resolve_output_dir],
        "transcript": _transcript(ctx)}


def _resolve_outcome(ctx: Context, res, rel: str, what: str) -> None:
    ctx.write_json(rel, res.to_dict())
    if res.status == "blocked_uncertain":
        raise NeedsInput("RESOLVE_UNCERTAIN", f"{what}: a Resolve step may or may not have happened and is not repeated",
                         f"inspect the timeline in Resolve and follow {rel}")
    if not res.ok:
        raise StageFailed("RESOLVE_" + res.status.upper(), what,
                          [f"{p.get('code')}: {p.get('message')}" for p in res.problems] + [str(d) for d in res.differences])


def _assemble(ctx: Context, plan, round_no: int):
    from timeline_assembly import assemble
    args, kw = _resolve_args(ctx, plan, round_no)
    # Decided once per version and kept, because a resumed assembly must get the same request again.
    choice = f"resolve/{_version(ctx, plan, round_no)}-create-project.json"
    if not (ctx.dir / choice).exists():
        ctx.write_json(choice, ctx.cfg.resolve_create_project and ctx.cfg.resolve_project not in args[1].project_names())
    res = assemble(*args, **kw, create_project=ctx.read_json(choice))
    _resolve_outcome(ctx, res, f"resolve/assembly-r{round_no}.json", f"timeline version {round_no}")
    for n in res.notices:
        ctx.warn(f"Resolve timeline: {n.get('code')}: {n.get('message')}")
    return res


def _render_resolve(ctx: Context, plan, round_no: int) -> str:
    """Render the assembled version in Resolve and copy the file into the project folder."""
    from timeline_assembly import render_timeline
    args, kw = _resolve_args(ctx, plan, round_no)
    res = render_timeline(*args, **kw)
    _resolve_outcome(ctx, res, f"resolve/render-r{round_no}.json", f"render of version {round_no}")
    target = ctx.path(f"review_renders/review-r{round_no}.mp4")
    shutil.copyfile(Path(ctx.cfg.resolve_output_dir) / f"{ctx.dir.name}-{_version(ctx, plan, round_no)}.mp4", target)
    return str(target)


def resolve_assembly(ctx: Context) -> StageResult:
    if ctx.cfg.backend == "local":
        return StageResult(summary="local backend: the plan is rendered with ffmpeg and no Resolve timeline is built", skipped=True)
    res = _assemble(ctx, _plan_from(ctx, PLAN), 1)
    return StageResult(("resolve/assembly-r1.json",), f"Resolve timeline built and read back: {len(res.operations)} operations")


def _room(ctx: Context, plan, copies: float = 1) -> None:
    """A full disk in the middle of a render costs an hour and says little. `copies`: full-size files this stage writes; a review copy is
    about a tenth of one."""
    pixels = plan.timeline.width * plan.timeline.height
    frames = next((q.expected["frames"] for q in plan.qc_expectations if q.kind == "total_duration_frames"), 0)
    seconds = frames * plan.timeline.frame_rate.den / plan.timeline.frame_rate.num
    need = RESERVE_BYTES + int(copies * seconds * BYTES_PER_PIXEL_SECOND * pixels)
    free = shutil.disk_usage(ctx.dir).free
    if free < need:
        raise NeedsInput("DISK_SPACE", f"about {need / 1e9:.1f} GB are needed for rendering and {free / 1e9:.1f} GB are free",
                         "free some space on the drive of the project folder, then run again. Do not delete files inside the project: "
                         "superseded/ holds the only copy of earlier videos, and later stages still read review_renders/")


def _render_local(ctx: Context, plan, rel: str, profile: str) -> Path:
    from local_render import LoudnessTarget, render_plan
    out = ctx.path(rel)
    res = render_plan(plan, out, profile=profile, allowed_output_roots=_roots(ctx), overwrite=True,
                      loudness=LoudnessTarget() if profile == "final" else None)
    if not res.ok:
        raise StageFailed("RENDER_FAILED", f"{rel} could not be rendered", [str(p) for p in res.problems])
    for p in res.problems:
        ctx.warn(f"{rel}: {p.code}: {p.message}")
    return out


def _qc(ctx: Context, plan, path, profile: str, backend: str | None = None):
    from quality_control import run_qc
    return run_qc(plan, path, profile=profile, transcript=_transcript(ctx), backend=backend or ctx.cfg.backend)


def _require_pass(report, what: str, notes: tuple = ()) -> None:
    """"incomplete" is not a pass: a check that could not run is a reason to stop, not to deliver."""
    if report.verdict != "pass":
        raise StageFailed("QC_" + report.verdict.upper(), f"{what} did not pass quality control",
                          [*notes, *(f"{i.severity} {i.code} at {i.timecode or 'the whole file'}: {i.evidence}" for i in report.issues),
                           *(f"check {c.check_id} was not run: {c.reason}" for c in report.checks if c.status == "not_run")][:40])


def _write_qc(ctx: Context, rel: str, report) -> tuple[str, str]:
    from quality_control import render_markdown
    md = str(Path(rel).with_suffix(".md")).replace("\\", "/")
    ctx.path(md).write_text(render_markdown(report), encoding="utf-8")
    return ctx.write_json(rel, report.to_dict()), md


def review_iteration(ctx: Context) -> StageResult:
    """Review copy, checks, and at most `max_qc_rounds` targeted corrections. A correction makes a new plan version."""
    from quality_control import revision_loop
    plan = _plan_from(ctx, PLAN)
    _room(ctx, plan, 0.1 * ctx.cfg.max_qc_rounds)
    stopped: list[NeedsInput] = []

    def render(p, round_no):
        if stopped:             # the loop records a failed render and goes on; an open question about Resolve must end it
            raise stopped[0]
        if ctx.cfg.backend == "local":
            return ctx.op(f"review-render-r{round_no}", f"render review copy {round_no}",
                          lambda: _render_local(ctx, p, f"review_renders/review-r{round_no}.mp4", "review"), str)
        try:
            if round_no > 1:
                _assemble(ctx, p, round_no)
            return _render_resolve(ctx, p, round_no)
        except NeedsInput as exc:
            stopped.append(exc)
            raise

    def render_with_reason(p, round_no):        # the loop keeps only the message of a failed render
        try:
            return render(p, round_no)
        except StageFailed as exc:
            raise StageFailed(exc.code, "; ".join((exc.message, *exc.details))) from exc

    loop = revision_loop(plan, render_with_reason, qc=lambda p, path, **kw: _qc(ctx, p, path, "review"), max_rounds=ctx.cfg.max_qc_rounds,
                         backend=ctx.cfg.backend)
    if stopped:
        raise stopped[0]
    ctx.write_json("qc/review_rounds.json", loop.to_dict())
    outputs = _write_qc(ctx, QC_REVIEW, loop.report)
    _require_pass(loop.report, "the review copy", tuple(f"round {r.number}: {r.render_error}" for r in loop.rounds if r.render_error))
    ctx.write_json(FINAL_PLAN, loop.plan.to_dict())
    return StageResult((FINAL_PLAN, "qc/review_rounds.json", *outputs),
                       f"review copy passed after {len(loop.rounds)} round(s): {loop.stopped_because}")


def _fits(ctx: Context, rel: str, places) -> list[dict]:
    """The finished file against what each platform accepts. A misfit is for a person to weigh, not a failed video."""
    from upload_checks import check_delivery
    from upload_checks.incoming import play
    played, out = play(ctx.dir / rel), []
    for key in places:
        r = check_delivery(ctx.dir / rel, key, played=played)
        problems = [p for p in r.problems if p.code != "TEXTS_NOT_CHECKED"]         # title and description do not exist yet
        out.append({"file": rel, "platform": key, "fits": not any(p.level in ("refused", "unknown") for p in problems),
                    "facts": r.facts, "problems": [dict(vars(p)) for p in problems]})
        for p in problems:
            ctx.warn(f"{rel} for {key}, {p.level}: {p.message}")
    return out


def long_form_delivery(ctx: Context) -> StageResult:
    from edit_plan import plan_hash
    plan = _plan_from(ctx, FINAL_PLAN)
    _room(ctx, plan)
    if ctx.cfg.backend == "local":
        ctx.op(f"final-render-{plan_hash(plan)[:12]}", "render the long-form video",
               lambda: _render_local(ctx, plan, CANDIDATE, "final"), str)
    else:       # Resolve's own full-size render of exactly this plan already passed review
        rounds = ctx.read_json("qc/review_rounds.json")["rounds"]
        good = [x["render_path"] for x in rounds if x["plan_hash"] == plan_hash(plan) and x["render_path"]]
        shutil.copyfile(good[-1], ctx.path(CANDIDATE))
    report = _qc(ctx, plan, ctx.dir / CANDIDATE, "final")
    outputs = _write_qc(ctx, QC_FINAL, report)
    _require_pass(report, "the final video")
    ctx.path(CANDIDATE).replace(ctx.path(LONG_FORM))        # final_exports/ holds only files that passed
    credits = ctx.read_json(MANIFEST).get("attribution_text") or ""
    ctx.write_json("final_exports/delivery.json", {
        "file": LONG_FORM, "plan_hash": plan_hash(plan), "backend": ctx.cfg.backend,
        "resolve_timeline": ctx.cfg.backend == "resolve", "credits_for_the_description": credits})
    checks = ctx.write_json(f"final_exports/{PLATFORM_CHECKS}", _fits(ctx, LONG_FORM, ("youtube",)))
    return StageResult((LONG_FORM, "final_exports/delivery.json", checks, *outputs), "long-form video rendered and checked")


def _subject_hints(ctx: Context, brief, inv: dict) -> dict:
    """Where the subject seems to be in the ranges of the short ideas: from visible faces when a model file is set, otherwise, and where no
    face is found, estimated from movement (`short_form/motion.py`). Neither may stop the shorts: without an answer the framing is the usual one."""
    from short_form.motion import subject_hints
    faces = _face_hints(ctx)
    used = {"faces": 0, "movement": 0, "none": 0}

    def hints(s: dict, a: float, b: float) -> list[dict]:
        rows, how = faces(s, a, b), "faces"
        if not rows:
            rows, how = subject_hints(s["path"], a, b, width=s["width"], height=s["height"]), "movement"
        used[how if rows else "none"] += 1
        return rows

    out: dict[str, list[dict]] = {}
    for s in inv["sources"]:
        ranges = sorted((r.start_s, r.end_s) for c in brief.short_concepts for r in c.ranges if r.source_id == s["source_id"])
        joined: list[list[float]] = []
        for a, b in ranges:
            if joined and a <= joined[-1][1]:
                joined[-1][1] = max(joined[-1][1], b)
            else:
                joined.append([a, b])
        if s["has_video"] and s["width"] and s["width"] > s["height"]:
            rows = [h for a, b in joined for h in hints(s, a, b)]
            if rows:
                out[s["source_id"]] = rows
    ctx.write_json(FRAMING, {"model": bool(ctx.cfg.people_model), "ranges_answered_by": used, "hints": out})
    return out


def _face_hints(ctx: Context):
    """(source, from, to) -> rows, from the optional face model. Whatever goes wrong with it is said once and the answer is then empty."""
    if not ctx.cfg.people_model:
        return lambda s, a, b: []
    from subject_detection import FaceDetector, Unavailable, subject_hints
    make = ctx.services.face_detector or FaceDetector
    try:
        detector = make(ctx.cfg.people_model)
    except Exception as exc:  # noqa: BLE001 - Unavailable, or the runtime fails while it loads the model
        why = str(exc) if isinstance(exc, Unavailable) else f"{type(exc).__name__}: {exc}"
        ctx.warn(f"people detection is not available, the shorts are framed from movement: {why}")
        return lambda s, a, b: []
    broken = []

    def ask(s: dict, a: float, b: float) -> list[dict]:
        if broken:
            return []
        try:
            return subject_hints(s["path"], a, b, width=s["width"], height=s["height"], detector=detector)
        except Exception as exc:  # noqa: BLE001 - a program from outside; the shorts do not depend on it
            broken.append(exc)
            ctx.warn(f"people detection stopped ({type(exc).__name__}: {exc}); from here on the shorts are framed from movement")
            return []
    return ask


def short_form(ctx: Context) -> StageResult:
    """Every short is rendered and checked on its own. One that fails stays in review_renders/ and is reported; the others go on."""
    if not ctx.cfg.shorts:
        return StageResult(summary="shorts are switched off for this project", skipped=True)
    from short_form import ShortsConfig, derive_shorts
    inv = M.inventory(ctx.project, ctx.cfg)
    quiet = {k: [(g["start_s"], g["end_s"]) for g in v] for k, v in M.quiet_gaps(ctx.project, ctx.cfg).items()}
    brief = _brief(ctx)
    res = derive_shorts(brief, inv, _transcript(ctx), backend="local", project_slug=ctx.dir.name, quiet=quiet,
                        material=_material(ctx), subject_hints=_subject_hints(ctx, brief, inv), config=ShortsConfig(**_preferred(ctx, {"shorts": {}})["shorts"]))
    made, failed, fits = [], [], []
    for s in res.shorts:
        rel = f"short_form/{s.concept_id}"
        ctx.write_json(f"{rel}/plan.json", s.plan.to_dict())
        try:
            path = ctx.op(f"short-{s.concept_id}", f"render short {s.concept_id}",
                          lambda: _render_local(ctx, s.plan, f"review_renders/short-{s.concept_id}.mp4", "final"), str)
            report = _qc(ctx, s.plan, path, "final", "local")
            _write_qc(ctx, f"{rel}/qc.json", report)
            _require_pass(report, f"short {s.concept_id}")
            path.replace(ctx.path(f"{rel}/{s.concept_id}.mp4"))
        except StageFailed as exc:
            failed.append({"concept_id": s.concept_id, "reason": str(exc), "details": list(exc.details)})
            ctx.warn(f"short {s.concept_id} was not delivered: {exc}")
            continue
        made.append({"concept_id": s.concept_id, "file": f"{rel}/{s.concept_id}.mp4"})
        fits += _fits(ctx, made[-1]["file"], [p.key for p in res.profiles])
    ctx.write_json(SHORTS_INDEX, {"delivered": made, "failed": failed, "derivation": res.to_dict()})
    if failed and not made:
        raise StageFailed("NO_SHORT_PASSED", "no short passed quality control", [f["reason"] for f in failed])
    checks = ctx.write_json(f"short_form/{PLATFORM_CHECKS}", fits)
    return StageResult((SHORTS_INDEX, checks, *[m["file"] for m in made]),
                       f"{len(made)} short(s) delivered, {len(failed)} failed checks, {len(res.rejected)} ideas rejected")


def _costs(ctx: Context) -> None:
    """The work of this project in its cost ledger, and what it adds up to. Without a price list there is no estimate."""
    from costs import CostError, Ledger, PriceList, ledger_file, load_prices, render, stage_entries, summarize
    try:
        prices = load_prices(ctx.cfg.prices) if ctx.cfg.prices else PriceList()
    except (OSError, CostError) as exc:
        raise NeedsInput("PRICES_INVALID", str(exc), "correct the price list, or set prices=null") from exc
    ledger = Ledger(ledger_file(ctx.dir))
    entries, problems = stage_entries(ctx.dir)
    ledger.add_new(entries)
    known, damaged = ledger.read()
    total = summarize(known, prices, [*problems, *damaged])
    ctx.write_json(COSTS, total)
    ctx.path(COSTS_TEXT).write_text(render(total) + "\n", encoding="utf-8")


def completion(ctx: Context) -> StageResult:
    """Prove the originals are untouched and write the project report. Creator DNA is not updated here: learning needs the
    creator's review (analysis/media/dna_handoff.json holds what is eligible)."""
    report = ingest.verify_sources(ctx.project, deep=True)
    if report["problems"]:
        raise StageFailed("ORIGINALS_CHANGED", "an original is missing or changed",
                          [f"{r['name']}: {r['status']} {r['detail']}" for r in report["rows"] if r["status"] != "ok"])
    _costs(ctx)
    from .report import render_report
    ctx.path("REPORT.md").write_text(render_report(ctx), encoding="utf-8")
    return StageResult(("REPORT.md", COSTS, COSTS_TEXT), f"{report['checked']} original(s) unchanged; report written")


HANDLERS = {"ingest": ingest_stage, "understand": understand, "research": research, "creative_plan": creative_plan,
            "asset_acquisition": asset_acquisition, "plan_validation": plan_validation, "resolve_assembly": resolve_assembly,
            "review_iteration": review_iteration, "long_form_delivery": long_form_delivery, "short_form": short_form,
            "completion": completion}
