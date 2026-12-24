"""From the project's inventory and analysis files to the inputs of the creative and editing packages.

Rules: original source times are kept; nothing is attributed to the creator without authoritative evidence in the attribution
store; the wording is the reviewed one where a named person reviewed it, otherwise the engine's, marked unverified.
"""
from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any

from creator_state import ingest, util
from creator_state.project import Project
from media_analysis import pipeline as analysis

from .config import ProductionConfig
from .errors import NeedsInput

EDGE_MARGIN_S = 0.15        # quiet kept before and after the words of a line; an implementer default
SLIVER_S = 0.15
DRIFT_S = 0.3
MIN_LINE_S = 0.3
CHOICE = "analysis/chosen_transcripts.json"
AUDIO_ONLY_RATE = Fraction(25)      # frame grid for a sound-only source when no video sets one


def items(project: Project) -> list[dict]:
    m = ingest.load_manifest(project)
    if m is None:
        raise NeedsInput("NOT_INGESTED", "the project has no media inventory", "python -B -m production start <folder>")
    return m["items"]


def dialogue_items(project: Project, cfg: ProductionConfig) -> tuple[list[dict], list[str]]:
    """(sources that carry the story, notes about media left out). Nothing is synchronised, so a separate sound recording of the
    same speech must not be used next to the camera's own sound: that would tell the story twice."""
    usable = [i for i in items(project) if i["status"] == "ok" and i["media_type"] in ("video", "audio") and i["audio"]]
    notes = []
    dup = [i for i in usable if i.get("duplicate_of")]
    usable = [i for i in usable if not i.get("duplicate_of")]
    notes += [f"{i['name']}: identical copy of another file, not used" for i in dup]
    if cfg.dialogue_sources:
        names = {i["name"] for i in usable}
        missing = [n for n in cfg.dialogue_sources if n not in names]
        if missing:
            raise NeedsInput("DIALOGUE_SOURCE_UNKNOWN", f"not in the inventory (or without sound): {', '.join(missing)}",
                             "correct dialogue_sources in production.json")
        chosen = [i for i in usable if i["name"] in cfg.dialogue_sources]
    else:
        chosen = [i for i in usable if i["media_type"] == "video"] or usable
    for i in items(project):
        if i in chosen or i in dup or i["media_type"] not in ("video", "audio", "image"):
            continue
        why = ("could not be read" if i["status"] != "ok" or i["audio"] is None and i["media_type"] != "image" else "has sound but is not a dialogue source" if i["audio"] else
               "has no sound" if i["media_type"] == "video" else "is a picture")
        notes.append(f"{i['name']}: not used in this edit, because it {why}")
    if not chosen:
        raise NeedsInput("NO_DIALOGUE_SOURCE", "no recording with sound was found", "add footage and ingest again")
    vfr = [i["name"] for i in chosen if i["video"] and i["video"][0]["frame_rate"]["kind"] != "constant"]
    if vfr:
        raise NeedsInput("VARIABLE_FRAME_RATE", f"no exact constant frame rate: {', '.join(vfr)}; cuts would drift",
                         "convert these files to a constant frame rate yourself and ingest the converted copies")
    return chosen, notes


def _seconds(value: Any) -> Fraction:
    return Fraction(repr(float(value)))


def inventory(project: Project, cfg: ProductionConfig, extra_sources: list[dict] = ()) -> dict:
    """The inventory in the shape `edit_plan` and `editor` read."""
    chosen, _ = dialogue_items(project, cfg)
    video = next((i for i in chosen if i["video"]), None)
    base = Fraction(video["video"][0]["frame_rate"]["fps_rational"]) if video else AUDIO_ONLY_RATE
    sources = []
    for i in chosen:
        v = i["video"][0] if i["video"] else None
        rate = Fraction(v["frame_rate"]["fps_rational"]) if v else base
        seconds = (v or {}).get("duration_seconds") or (i["container"] or {}).get("duration_seconds")
        frames = (v or {}).get("nb_frames") or (int(_seconds(seconds) * rate) if seconds else 0)
        if frames < 1:
            raise NeedsInput("DURATION_UNKNOWN", f"{i['name']}: neither frame count nor duration is known",
                             "check the file; re-ingest with ffprobe available")
        sources.append({"source_id": i["id"], "path": i["path"], "frame_rate": {"num": rate.numerator, "den": rate.denominator},
                        "duration_frames": frames, "content_hash": i["file"]["sha256"] or util.sha256_file(Path(i["path"])),
                        "origin": "creator_recording", "has_video": bool(v), "has_audio": True,
                        "width": v and v["display_width"], "height": v and v["display_height"]})
    width, height = cfg.width, cfg.height
    if width is None:
        width, height = ((video["video"][0]["display_width"], video["video"][0]["display_height"]) if video else (1920, 1080))
        width, height = width - width % 2, height - height % 2
    return {"sources": sources + list(extra_sources),
            "timeline": {"name": f"{project.dir.name} long form", "frame_rate": {"num": base.numerator, "den": base.denominator},
                         "width": width, "height": height}}


def transcripts(project: Project, cfg: ProductionConfig) -> dict:
    """media id -> the transcript the understand stage chose, with a person's corrections applied."""
    choice = json.loads((project.dir / CHOICE).read_text(encoding="utf-8"))
    ids = [i["id"] for i in dialogue_items(project, cfg)[0]]
    return {t.original.media_id: t for t in analysis._load_all(project, ids)[0]
            if choice.get(t.original.media_id) == t.original.transcript_id}


def speaker_of(store, media_id: str, start_s: float, end_s: float) -> str | None:
    """"creator" or "other" only on authoritative evidence that covers the range; otherwise None (unknown)."""
    from speaker_attribution import Channel, Identity, Status
    r = store.resolve(media_id, Channel.SPEECH, start_s, end_s)
    if r.status not in (Status.CONFIRMED, Status.CONFIRMED_VIA_CLUSTER):
        return None
    return {Identity.CREATOR: "creator", Identity.OTHER_IDENTIFIED: "other"}.get(r.identity)


def speech_span(start: float, end: float, quiet: list[tuple[float, float]], others: list[tuple[float, float]] = (),
                words: list[tuple[float, float]] = ()) -> tuple[float, float]:
    """The line with its edges moved to where the measured sound begins and ends. Recognition counts a pause to the sentence
    before or after it, and its times drift; a cut may never fall inside a line, so such a pause could not be shortened.

    Quiet at an edge is taken off. A sliver of sound (up to SLIVER_S) between the edge and a pause is given up only when the
    sound it belongs to lies mostly inside another line; otherwise it is this line's own first or last word. A word that has
    its own time is never given up. EDGE_MARGIN_S of quiet stays, because word endings are soft. A line that would nearly
    vanish is left alone: then the measurement or the recognition is wrong."""
    quiet = sorted(q for q in quiet if q[1] - q[0] >= 2 * EDGE_MARGIN_S)

    def belongs_to_another(x0: float, x1: float, edge: float) -> bool:
        """Another line covers most of this sound and reaches up to this line's edge."""
        return x1 > x0 and any(min(x1, e) - max(x0, s) >= 0.5 * (x1 - x0) and s <= edge + 0.1 and e >= edge - 0.1
                               for s, e in others)

    a, b = start, end
    for n, (g0, g1) in enumerate(quiet):
        before = quiet[n - 1][1] if n else 0.0
        after = quiet[n + 1][0] if n + 1 < len(quiet) else g1 + 1.0
        if g0 - SLIVER_S <= start <= g1 + DRIFT_S and g1 < end and (
                start >= g0 or belongs_to_another(max(before, g0 - 1.0), g0, start)):
            a = g1 - EDGE_MARGIN_S
        if g0 - DRIFT_S <= end <= g1 + SLIVER_S and start < g0 and (
                end <= g1 or belongs_to_another(g1, min(after, g1 + 1.0), end)):
            b = g0 + EDGE_MARGIN_S
            break               # a later pause is not at this line's end
    if words:
        a, b = min(a, words[0][0]), max(b, words[-1][1])
    return (a, b) if b - a >= MIN_LINE_S else (start, end)


def _spans(t, quiet: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """speech_span for every line of one transcript."""
    lines = [(s.original.start_s, s.original.end_s) for s in t.segments]
    return [speech_span(*line, quiet, lines[max(0, n - 3):n] + lines[n + 1:n + 4],
                        [(w.start_s, w.end_s) for w in s.original.words or ()])
            for n, (line, s) in enumerate(zip(lines, t.segments))]


def segments(project: Project, cfg: ProductionConfig) -> list[dict]:
    """Transcript segments for the Creative Director, with speaker and review status."""
    store = analysis.attribution_store(project)
    gaps = quiet_gaps(project, cfg)
    out = []
    for mid, t in transcripts(project, cfg).items():
        quiet = [(g["start_s"], g["end_s"]) for g in gaps.get(mid, ())]
        for s, (start, end) in zip(t.segments, _spans(t, quiet)):
            o = s.original
            out.append({"source_id": mid, "start_s": start, "end_s": end, "text": s.text,
                        "verification": "reviewed" if s.reviewed else "unverified",
                        "speaker": speaker_of(store, mid, o.start_s, o.end_s)})
    return out


def frame_transcript(project: Project, cfg: ProductionConfig, inv: dict) -> dict:
    """{source_id: [{start_frame, end_frame, text, speaker, words?}]}: source frames, half-open, start rounded down and end up."""
    out: dict[str, list] = {}
    loaded = transcripts(project, cfg)
    store = analysis.attribution_store(project)
    gaps = quiet_gaps(project, cfg)
    for src in inv["sources"]:
        quiet = [(g["start_s"], g["end_s"]) for g in gaps.get(src["source_id"], ())]
        t = loaded.get(src["source_id"])
        if t is None:
            continue
        rate = Fraction(src["frame_rate"]["num"], src["frame_rate"]["den"])
        last = src["duration_frames"]

        def span(a, b):
            lo = min(int(_seconds(a) * rate), last - 1)
            return lo, max(lo + 1, min(math.ceil(_seconds(b) * rate), last))
        rows = []
        for s, edges in zip(t.segments, _spans(t, quiet)):
            a, b = span(*edges)
            row = {"start_frame": a, "end_frame": b, "text": s.text,
                   "speaker": speaker_of(store, src["source_id"], s.original.start_s, s.original.end_s)}
            if s.original.words and s.text == s.original.text:      # a corrected wording has no word times
                row["words"] = [dict(zip(("start_frame", "end_frame"), span(w.start_s, w.end_s)), text=w.text)
                                for w in s.original.words]
            rows.append(row)
        out[src["source_id"]] = rows
    return out


def quiet_gaps(project: Project, cfg: ProductionConfig) -> dict:
    ids = [i["id"] for i in dialogue_items(project, cfg)[0]]
    out = {}
    for a in analysis._load_all(project, ids)[1]:
        out[a.media_id] = [{"start_s": g.start_s, "end_s": g.end_s, "kind": "quiet"} for g in a.gaps]
    return out
