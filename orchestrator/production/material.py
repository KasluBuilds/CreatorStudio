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
HEARD = "analysis/recognition_warnings.json"      # transcript id -> what the engine warned about; a transcript is recognised once and used often


def items(project: Project) -> list[dict]:
    m = ingest.load_manifest(project)
    if m is None:
        raise NeedsInput("NOT_INGESTED", "the project has no media inventory", "python -B -m production start <folder>")
    return m["items"]


def label(item: dict) -> str:
    """How a recording is called in messages: its place in the footage folder, because two folders may hold the same name."""
    return item.get("relative_to_source") or item["name"]


def pick(pool: list[dict], key: str, setting: str) -> dict | None:
    """The recording a person named: by its place in the footage folder, its id, or its bare name when only one has it."""
    key = str(key).replace("\\", "/")
    hits = [i for i in pool if key in (i["id"], i.get("relative_to_source"))] or [i for i in pool if i["name"] == key]
    if len(hits) > 1:
        raise NeedsInput("FILE_NAME_AMBIGUOUS", f"{setting}: {key!r} fits {', '.join(f'{label(i)} ({i['id']})' for i in hits)}",
                         f"write the place in the footage folder or the id in {setting} instead of the bare name")
    return hits[0] if hits else None


def transcript_files(project: Project, cfg: ProductionConfig) -> dict[str, str]:
    """media id -> the transcript file a person gave for it."""
    everything = items(project)
    pool = [i for i in everything if not i.get("duplicate_of")]
    out: dict[str, str] = {}
    for key, file in cfg.transcripts.items():
        item = pick(pool, key, "transcripts") or pick(everything, key, "transcripts")
        if item is None:
            raise NeedsInput("TRANSCRIPT_FOR_UNKNOWN_FILE", f"transcripts names a file that is not in the inventory: {key}",
                             "use the exact file name of the recording, or its place in the footage folder such as phone/clip.mp4")
        if out.get(item["id"], file) != file:
            raise NeedsInput("FILE_NAME_AMBIGUOUS", f"transcripts gives two files for {label(item)}", "keep one of them")
        out[item["id"]] = file
    return out


def dialogue_items(project: Project, cfg: ProductionConfig) -> tuple[list[dict], list[str]]:
    """(sources that carry the story, notes about media left out). Nothing is synchronised, so a separate sound recording of the
    same speech must not be used next to the camera's own sound: that would tell the story twice."""
    usable = [i for i in items(project) if i["status"] == "ok" and i["media_type"] in ("video", "audio") and i["audio"]]
    notes = []
    dup = [i for i in usable if i.get("duplicate_of")]
    usable = [i for i in usable if not i.get("duplicate_of")]
    notes += [f"{label(i)}: identical copy of another file, not used" for i in dup]
    if cfg.dialogue_sources:
        named = {n: pick(usable, n, "dialogue_sources") for n in cfg.dialogue_sources}
        missing = [n for n, i in named.items() if i is None]
        if missing:
            raise NeedsInput("DIALOGUE_SOURCE_UNKNOWN", f"not in the inventory (or without sound): {', '.join(missing)}",
                             "correct dialogue_sources in production.json")
        wanted = {i["id"] for i in named.values()}
        chosen = [i for i in usable if i["id"] in wanted]
    else:
        chosen = [i for i in usable if i["media_type"] == "video"] or usable
    for i in items(project):
        if i in chosen or i in dup or i["media_type"] not in ("video", "audio", "image"):
            continue
        why = ("could not be read" if i["status"] != "ok" or i["audio"] is None and i["media_type"] != "image" else "has sound but is not a dialogue source" if i["audio"] else
               "has no sound" if i["media_type"] == "video" else "is a picture")
        notes.append(f"{label(i)}: not used in this edit, because it {why}")
    if not chosen:
        raise NeedsInput("NO_DIALOGUE_SOURCE", "no recording with sound was found", "add footage and ingest again")
    mute = [label(i) for i in chosen if not i["video"]]
    if mute:
        raise NeedsInput("NO_PICTURE", f"only sound, no picture: {', '.join(mute)}; the pipeline edits recordings that have both",
                         "add the video recording, or name only recordings with a picture in dialogue_sources")
    vfr = [label(i) for i in chosen if i["video"][0]["frame_rate"]["kind"] != "constant"]
    if vfr:
        raise NeedsInput("VARIABLE_FRAME_RATE", f"no exact constant frame rate: {', '.join(vfr)}; cuts would drift",
                         "make copies with a constant frame rate: python -B -m upload_checks make-constant <file> --out <new folder>, then start a "
                         "project with that folder. The originals stay as they are")
    return chosen, notes


def _seconds(value: Any) -> Fraction:
    return Fraction(repr(float(value)))


def _frames(item: dict) -> tuple[Fraction, int]:
    """(frame rate, number of frames) of the picture."""
    v = item["video"][0]
    rate = Fraction(v["frame_rate"]["fps_rational"])
    seconds = v.get("duration_seconds") or (item["container"] or {}).get("duration_seconds")
    frames = v.get("nb_frames") or (int(_seconds(seconds) * rate) if seconds else 0)
    if frames < 1:
        raise NeedsInput("DURATION_UNKNOWN", f"{label(item)}: neither frame count nor duration is known",
                         "check the file; re-ingest with ffprobe available")
    return rate, frames


def inventory(project: Project, cfg: ProductionConfig, extra_sources: list[dict] = ()) -> dict:
    """The inventory in the shape `edit_plan` and `editor` read."""
    chosen, _ = dialogue_items(project, cfg)
    first = chosen[0]["video"][0]
    base = _frames(chosen[0])[0]
    sources = []
    for i in chosen:
        v = i["video"][0]
        rate, frames = _frames(i)
        sources.append({"source_id": i["id"], "path": i["path"], "frame_rate": {"num": rate.numerator, "den": rate.denominator},
                        "duration_frames": frames, "content_hash": i["file"]["sha256"] or util.sha256_file(Path(i["path"])),
                        "origin": "creator_recording", "has_video": True, "has_audio": True,
                        "width": v["display_width"], "height": v["display_height"]})
    width, height = cfg.width, cfg.height
    if width is None:
        width, height = first["display_width"], first["display_height"]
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


def speaker_of(store, media_id: str, start_s: float, end_s: float) -> tuple[str | None, str]:
    """("creator" or "other", "") only on authoritative evidence that covers the range; otherwise (None, why nobody is named).
    A line of which a part belongs to somebody else is nobody's: it cannot be taken apart without word times."""
    from speaker_attribution import Channel, Identity, Status

    def who(a: float, b: float) -> str | None:
        r = store.resolve(media_id, Channel.SPEECH, a, b)
        return {Identity.CREATOR: "creator", Identity.OTHER_IDENTIFIED: "other"}.get(r.identity) \
            if r.status in (Status.CONFIRMED, Status.CONFIRMED_VIA_CLUSTER) else None
    edges = sorted({start_s, end_s} | {t for _, e in store.all_evidence() if e.media_id == media_id and e.scope == "span"
                                       for t in (e.start_s, e.end_s) if t is not None and start_s < t < end_s})
    parts = {who(a, b) for a, b in zip(edges, edges[1:]) if b - a > SLIVER_S} - {None}
    if len(parts) > 1:
        return None, "the statements name two different speakers for this line"
    whole = who(start_s, end_s)
    return (whole, "") if whole else (None, "nobody has said who speaks here")


def _speaker(store, item: dict, line, edges: tuple[float, float]) -> tuple[str | None, str]:
    """speaker_of for one transcript line, within what the recording holds."""
    length = (item["container"] or {}).get("duration_seconds")
    end = line.end_s if length is None else max(line.start_s + 0.001, min(line.end_s, float(length)))    # recognition may run over the end
    speaker, why = speaker_of(store, item["id"], line.start_s, end)
    rate, frames = _frames(item)
    if speaker and min(edges[1], end) > float(frames / rate) + DRIFT_S:
        return None, "the picture ends before this line does"
    return speaker, why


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
    out, by_id = [], {i["id"]: i for i in dialogue_items(project, cfg)[0]}
    for mid, t in transcripts(project, cfg).items():
        quiet = [(g["start_s"], g["end_s"]) for g in gaps.get(mid, ())]
        for s, (start, end) in zip(t.segments, _spans(t, quiet)):
            speaker, why = _speaker(store, by_id[mid], s.original, (start, end))
            lost = 0.0
            if speaker:                                        # the last line may run slightly over the end
                rate, frames = _frames(by_id[mid])
                sound = float((by_id[mid]["container"] or {}).get("duration_seconds") or end)
                picture = max(start + 0.001, float(frames / rate))
                lost, end = max(0.0, min(end, sound) - picture), min(end, picture)
            out.append({"source_id": mid, "start_s": start, "end_s": end, "text": s.text,
                        "verification": "reviewed" if s.reviewed else "unverified",
                        "speaker": speaker, **({"not_used_because": why} if why else {}),
                        **({"cut_off_s": round(lost, 2)} if lost > 0.05 else {})})
    return out


def frame_transcript(project: Project, cfg: ProductionConfig, inv: dict) -> dict:
    """{source_id: [{start_frame, end_frame, text, speaker, words?}]}: source frames, half-open, start rounded down and end up."""
    out: dict[str, list] = {}
    loaded = transcripts(project, cfg)
    store = analysis.attribution_store(project)
    gaps, by_id = quiet_gaps(project, cfg), {i["id"]: i for i in dialogue_items(project, cfg)[0]}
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
                   "speaker": _speaker(store, by_id[src["source_id"]], s.original, edges)[0]}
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
