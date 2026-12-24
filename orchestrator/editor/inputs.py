"""Input checks and conversion. Bad input becomes a coded refusal (or, for one asset, a reason to skip it)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Sequence

from edit_plan import frames, paths
from edit_plan.fidelity import GENERATED_ORIGINS
from edit_plan.schema import ORIGINS, RIGHTS, Rate, SourceEntry

from .text import tokens

PICTURE_KINDS = ("b_roll", "diagram")
ASSET_KINDS = PICTURE_KINDS + ("title_card", "label", "music", "sfx")
_DEFAULT_ORIGIN = {"b_roll": "stock_footage", "music": "music", "sfx": "sfx"}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class Refusal(Exception):
    """The edit cannot be built. `problems`: (code, message) pairs that say what is wrong and what is needed."""

    def __init__(self, *problems: tuple[str, str]):
        super().__init__("; ".join(m for _, m in problems))
        self.problems = problems


@dataclass(frozen=True)
class Entry:
    """One transcript entry in source frames `[start, end)`; `words` has one time range per word of `text`, or None."""
    index: int
    start: int
    end: int
    text: str
    speaker: str | None = None
    words: tuple[tuple[int, int], ...] | None = None
    reviewed: bool | None = None            # None = the transcript does not say


@dataclass(frozen=True)
class Asset:
    asset_id: str
    kind: str
    source: SourceEntry
    keywords: tuple[str, ...]
    need_id: str | None


def is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def to_frame(seconds: Any, rate: frames.FrameRate, rounding: str) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{seconds!r} is not a time in seconds")
    return frames.seconds_to_frames(Fraction(repr(seconds)), rate, rounding)


def source_entry(d: Mapping[str, Any], source_id: str | None = None, **over: Any) -> SourceEntry:
    r = d["frame_rate"]
    values = dict(source_id=source_id or d["source_id"], path=d["path"], frame_rate=Rate(r["num"], r.get("den", 1)),
                  duration_frames=d["duration_frames"], content_hash=d["content_hash"],
                  origin=d.get("origin", "creator_recording"), has_video=d.get("has_video", True),
                  has_audio=d.get("has_audio", True), is_still=d.get("is_still", False), asset_id=d.get("asset_id"),
                  rights=d.get("rights"))
    values.update(over)
    return SourceEntry(**values)


def parse_transcript(transcript: Any, sources: Mapping[str, SourceEntry]) -> dict[str, list[Entry]]:
    """Strict: a transcript entry that cannot be read could hide speech under a cut, so the edit is refused."""
    if not isinstance(transcript, Mapping):
        raise Refusal(("EDITOR_TRANSCRIPT_INVALID", "the transcript must map source ids to entry lists"))
    out: dict[str, list[Entry]] = {}
    for sid, rows in transcript.items():
        src = sources.get(sid)
        if src is None:
            continue                                    # a source the inventory does not list is never placed
        rate = frames.to_rate(src.frame_rate)
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise Refusal(("EDITOR_TRANSCRIPT_INVALID", f"transcript of {sid!r} must be a list"))
        got = []
        for i, r in enumerate(rows):
            a = r.get("start_frame") if isinstance(r, Mapping) else None
            b = r.get("end_frame") if isinstance(r, Mapping) else None
            if not is_int(a) or not is_int(b) or not 0 <= a < b or not isinstance(r.get("text"), str):
                raise Refusal(("EDITOR_TRANSCRIPT_INVALID", f"transcript entry {i} of {sid!r} needs text and integer "
                                                            f"frames 0 <= start_frame < end_frame"))
            if a >= src.duration_frames:
                raise Refusal(("EDITOR_TRANSCRIPT_INVALID", f"transcript entry {i} of {sid!r} starts after the end of "
                                                            f"the source; it does not belong to this file"))
            b = min(b, src.duration_frames)
            speaker = r.get("speaker")
            ver = r.get("verification")
            got.append((a, b, r["text"], None if speaker is None else str(speaker), _words(r, rate, a, b),
                        None if ver is None else ver == "reviewed"))
        got.sort(key=lambda g: g[:2])
        out[sid] = [Entry(i, *g) for i, g in enumerate(got)]
    return out


def _words(row: Mapping[str, Any], rate: frames.FrameRate, a: int, b: int) -> tuple[tuple[int, int], ...] | None:
    """Word times, only if they fit the text word for word and run forward; otherwise None (timing is then estimated)."""
    ws = row.get("words")
    text_words = row["text"].split()
    if not isinstance(ws, Sequence) or isinstance(ws, (str, bytes)) or len(ws) != len(text_words) or not ws:
        return None
    out, prev = [], a
    for w, shown in zip(ws, text_words):
        if not isinstance(w, Mapping) or tokens(str(w.get("text", ""))) != tokens(shown):
            return None
        try:
            s = w["start_frame"] if "start_frame" in w else to_frame(w["start_s"], rate, "floor")
            e = w["end_frame"] if "end_frame" in w else to_frame(w["end_s"], rate, "ceil")
        except (KeyError, ValueError, TypeError):
            return None
        if not is_int(s) or not is_int(e) or e < s:
            return None
        s, e = min(max(s, prev), b), min(max(e, prev), b)
        out.append((s, e))
        prev = s
    return tuple(out)


def parse_audio(audio: Any, sources: Mapping[str, SourceEntry]) -> dict[str, list[tuple[int, int]]]:
    """Measured quiet per source as disjoint frame ranges (rounded inwards). A missing source was not measured."""
    if audio is None:
        return {}
    if not isinstance(audio, Mapping):
        raise Refusal(("EDITOR_AUDIO_INVALID", "audio must map source ids to measured ranges"))
    out: dict[str, list[tuple[int, int]]] = {}
    for sid, rows in audio.items():
        if sid not in sources:
            continue
        rate = frames.to_rate(sources[sid].frame_rate)
        got = []
        try:
            for r in rows:
                if r["kind"] != "quiet":
                    continue
                a, b = to_frame(r["start_s"], rate, "ceil"), to_frame(r["end_s"], rate, "floor")
                if r["end_s"] < r["start_s"]:
                    raise ValueError("a range ends before it starts")
                if a < b:
                    got.append((a, b))
        except (KeyError, TypeError, ValueError) as exc:
            raise Refusal(("EDITOR_AUDIO_INVALID", f"audio data of {sid!r}: {type(exc).__name__}: {exc}")) from None
        merged: list[tuple[int, int]] = []
        for a, b in sorted(got):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        out[sid] = merged
    return out


def parse_assets(assets: Any, sources: Mapping[str, SourceEntry], log) -> list[Asset]:
    """Usable, rights-cleared assets in id order. Every refused asset leaves a record with the reason."""
    if not isinstance(assets, Sequence) or isinstance(assets, (str, bytes)):
        raise Refusal(("EDITOR_ASSETS_INVALID", "assets must be a list"))
    out: list[Asset] = []
    taken = set(sources)
    seen: set[str] = set()
    origins = {paths.parts_of(s.path): s.origin for s in sources.values()}
    for i, d in sorted(enumerate(assets), key=lambda x: (str(x[1].get("asset_id")) if isinstance(x[1], Mapping) else "", x[0])):
        name = str(d.get("asset_id") or f"assets[{i}]")[:80] if isinstance(d, Mapping) else f"assets[{i}]"
        problem = _asset_problem(d)
        if problem is None and name in seen:
            problem = "the asset id is used twice"
        if problem is None:
            origin = d.get("origin") or _DEFAULT_ORIGIN.get(d["kind"], "graphic")
            if origins.setdefault(paths.parts_of(d["path"]), origin) != origin:
                problem = "the same file is already listed with another origin"
        if problem:
            log.add("asset", "skipped", f"asset {name!r} refused: {problem}", (f"assets[{i}]",), 1.0)
            continue
        seen.add(name)
        sid = name if _ID.match(name) and name not in taken else next(
            f"asset{n}" for n in range(1, len(assets) + len(taken) + 2) if f"asset{n}" not in taken)
        taken.add(sid)
        kind = d["kind"]
        still = d.get("is_still", False)
        out.append(Asset(name, kind, source_entry(d, sid, origin=origin,
                                                  has_video=d.get("has_video", kind not in ("music", "sfx")),
                                                  has_audio=not still and d.get("has_audio", kind in ("music", "sfx"))),
                         tuple(d.get("keywords") or ()), d.get("need_id")))
    return out


def _asset_problem(d: Any) -> str | None:
    if not isinstance(d, Mapping):
        return "it is not an object"
    if not isinstance(d.get("asset_id"), str) or not d["asset_id"].strip():
        return "it has no asset_id, so its rights cannot be traced"
    if d.get("rights") not in RIGHTS:
        return f"rights {d.get('rights')!r} are not cleared; needed: one of {', '.join(RIGHTS)}"
    kind = d.get("kind")
    if kind not in ASSET_KINDS:
        return f"kind {kind!r} is not one of {', '.join(ASSET_KINDS)}"
    origin = d.get("origin") or _DEFAULT_ORIGIN.get(kind, "graphic")
    if origin not in ORIGINS or origin == "generated_speech":
        return f"origin {origin!r} may not be used"
    if d["rights"] == "generated_local" and origin not in GENERATED_ORIGINS:
        return f"origin {origin!r} cannot have rights 'generated_local'"
    if (kind == "music") != (origin == "music"):
        return f"kind {kind!r} does not fit origin {origin!r}"
    r = d.get("frame_rate")
    if not isinstance(r, Mapping) or not is_int(r.get("num")) or not is_int(r.get("den", 1)) \
            or r["num"] < 1 or r.get("den", 1) < 1:
        return "frame_rate must be {num, den} with positive integers"
    try:
        frames.to_rate(Rate(r["num"], r.get("den", 1)))
    except frames.TimebaseError as exc:
        return str(exc)
    if not is_int(d.get("duration_frames")) or d["duration_frames"] < 1:
        return "duration_frames must be a positive integer"
    if not isinstance(d.get("content_hash"), str) or not _SHA.match(d["content_hash"]):
        return "content_hash must be the file's sha256"
    if not isinstance(d.get("path"), str) or paths.parts_of(d["path"]) is None:
        return "its path is not an absolute plain Windows path"
    kw = d.get("keywords") or ()
    if not isinstance(kw, (list, tuple)) or not all(isinstance(k, str) for k in kw):
        return "keywords must be a list of text"
    if not all(isinstance(d.get(k, False), bool) for k in ("is_still", "has_video", "has_audio")):
        return "is_still, has_video and has_audio must be true or false"
    if kind in PICTURE_KINDS and not d.get("has_video", True):
        return "it has no picture"
    if kind == "music" and not d.get("has_audio", True):
        return "it has no sound"
    return None
