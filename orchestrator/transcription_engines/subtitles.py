"""Transcripts made elsewhere: import of SRT, WebVTT and whisper JSON, and export of SRT / WebVTT for a person to check.

The wording is taken over exactly: no trimming, no Unicode normalisation, no correction. What is wrong with the file is
either an error (nothing is imported, all problems are listed) or a warning kept in the provenance notes.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from html.entities import html5
from pathlib import Path

from media_analysis.models import MediaAnalysisError, Provenance
from media_analysis.transcription import Transcript, TranscriptSegment, Word

from .errors import EngineError

MAX_BYTES = 50 * 2**20
END_SLACK_S = 0.5            # the same container rounding that media_analysis accepts
FORMATS = {".srt": "srt", ".vtt": "vtt", ".json": "json"}
_TIME = r"(?:(\d{1,4}):)?([0-5]\d):([0-5]\d)[%s](\d{3})"
_SRT_TIMING = re.compile(rf"^\s*{_TIME % ',.'}\s*-->\s*{_TIME % ',.'}(\s.*)?$")
_VTT_TIMING = re.compile(rf"^\s*{_TIME % '.'}\s*-->\s*{_TIME % '.'}(\s.*)?$")
# All that may follow the times on their line. Anything else there would be spoken words, lost without a trace.
_SRT_PLACE = re.compile(r"(?:\s+[XY][12]:\d+)*\s*")
_VTT_PLACE = re.compile(r"(?:\s+(?:vertical|line|position|size|align|region):\S+)*\s*")
# A timing line, also a damaged one, inside a text: the empty line in front of a new cue is missing.
_TIMING_IN_TEXT = re.compile(r"\d\s*-->|-->\s*\d|:\d\d(?:[.,]\d+)?\s*[-–—]+>\s*\d+:\d\d"
                             r"|:\d\d[.,]\d{3}\D{1,8}\d+:\d\d")
_VTT_TAG = re.compile(r"</?(?:[cibuv]|ruby|rt|lang)(?:[.\s][^>]*)?>|<\d[\d:.]*>")
_VTT_VOICE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>")
_VTT_REFERENCE = re.compile(r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


@dataclass
class _Reading:
    cues: list[tuple[str, float, float, str, tuple | None]] = field(default_factory=list)   # label, start, end, text, words
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    language: str | None = None


def _decode(data: bytes, name: str) -> str:
    if len(data) > MAX_BYTES:
        raise EngineError("IMPORT_TOO_LARGE", f"{name} is larger than {MAX_BYTES // 2**20} MB")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise EngineError("IMPORT_ENCODING", f"{name} is UTF-16; save it as UTF-8")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EngineError("IMPORT_ENCODING", f"{name} is not UTF-8 (byte {exc.start}); save it as UTF-8, guessing the "
                          "encoding could change the diacritics") from exc
    if "\0" in text:
        raise EngineError("IMPORT_ENCODING", f"{name} contains zero bytes and is not a text file in UTF-8")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _seconds(parts) -> float:
    hours, minutes, seconds, millis = parts
    return (int(hours or 0) * 3_600_000 + int(minutes) * 60_000 + int(seconds) * 1000 + int(millis)) / 1000


def _blocks(text: str) -> list[tuple[int, list[str]]]:
    out, current, start = [], [], 0
    for n, line in enumerate(text.split("\n") + [""], 1):
        if line.strip():
            if not current:
                start = n
            current.append(line)
        elif current:
            out.append((start, current))
            current = []
    return out


def _decode_references(body: str, line: int, reading: _Reading) -> str:
    """HTML character references (`&amp;`, `&#39;`), which WebVTT uses. Only complete ones that name a character."""
    def one(m: re.Match) -> str:
        ref = m[0]
        char = html5.get(ref[1:]) if ref[1] != "#" else html.unescape(ref)
        if not char or char == "\ufffd":
            reading.warnings.append(f"line {line}: {ref} is not a known character and was kept as it is")
            return ref
        return char
    return _VTT_REFERENCE.sub(one, body)


def _read_captions(text: str, timing: re.Pattern, reading: _Reading) -> None:
    """The shared block shape of SRT and WebVTT: an optional id line, a timing line, then the text."""
    vtt = timing is _VTT_TIMING
    number = None
    for line, block in _blocks(text):
        at = 0 if "-->" in block[0] else 1
        m = timing.match(block[at]) if len(block) > at else None
        if not m or (at == 1 and not vtt and not re.fullmatch(r"\s*[0-9]{1,9}\s*", block[0])):
            reading.errors.append(f"line {line}: no valid cue number and timing in {block[0][:60]!r}")
            continue
        if not (_VTT_PLACE if vtt else _SRT_PLACE).fullmatch(m[9] or ""):
            reading.errors.append(f"line {line + at}: unexpected text after the times: {m[9].strip()[:60]!r}")
            continue
        merged = next((n for n, l in enumerate(block[at + 1:], line + at + 1)
                       if _TIMING_IN_TEXT.search(l) or (vtt and "-->" in l)), None)
        if merged:
            reading.errors.append(f"line {merged}: a timing line inside a text; the empty line before the cue is missing")
            continue
        if at == 1 and not vtt:
            if number is not None and int(block[0]) != number + 1:
                reading.warnings.append(f"line {line}: cue number {int(block[0])} follows {number}; a cue may be missing")
            number = int(block[0])
        body = "\n".join(block[at + 1:])
        if vtt:
            plain = _VTT_TAG.sub("", body)
            if plain != body:
                names = ", ".join(v.strip() for v in _VTT_VOICE.findall(body))
                reading.warnings.append(f"line {line}: WebVTT markup removed" + (f" (speaker: {names})" if names else ""))
            body = _decode_references(plain, line, reading)
        elif re.search(r"</?[ibu]>|<font|\{\\", body):
            reading.warnings.append(f"line {line}: formatting marks are kept as part of the text")
        reading.cues.append((f"line {line}", _seconds(m.groups()[:4]), _seconds(m.groups()[4:8]), body, None))


def _read_vtt(text: str, reading: _Reading) -> None:
    lines = text.split("\n")
    if not re.match(r"^WEBVTT(?:[ \t]|$)", lines[0]):
        raise EngineError("IMPORT_MALFORMED", "the first line is not 'WEBVTT'")
    header = next((n for n, l in enumerate(lines) if not l.strip()), len(lines))
    if any("X-TIMESTAMP-MAP" in l for l in lines[:header]):
        raise EngineError("IMPORT_UNSUPPORTED", "X-TIMESTAMP-MAP moves all times; export the captions without it")
    if any("-->" in l for l in lines[:header]):
        raise EngineError("IMPORT_MALFORMED", "a cue follows 'WEBVTT' without an empty line")
    lines[:header] = [""] * header
    for start, block in _blocks("\n".join(lines)):       # comments and styles are not speech; keep the line numbers
        if re.match(r"^(?:NOTE|STYLE|REGION)(?:\s|$)", block[0]) and "-->" not in "\n".join(block):
            lines[start - 1:start - 1 + len(block)] = [""] * len(block)
    _read_captions("\n".join(lines), _VTT_TIMING, reading)


def _number(value, scale: float = 1.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value) / scale
    except OverflowError:
        return None
    return result if math.isfinite(result) else None


def _unit_scale(rows: list, duration_s: float | None, reading: _Reading) -> float:
    """1000 for milliseconds, 1 for seconds. A bare list does not say which: ffmpeg's filter writes whole milliseconds,
    other tools write seconds. Decided by evidence that a factor of 1000 cannot blur: fractions exclude milliseconds,
    the length of the recording excludes times beyond it, and nobody says over 60 or under 0.1 characters a second."""
    spans = [(_number(r.get("start")), _number(r.get("end")), len(r["text"].strip())) for r in rows
             if isinstance(r, dict) and isinstance(r.get("text"), str)]
    spans = [s for s in spans if s[0] is not None and s[1] is not None]
    if not spans:
        return 1.0                                     # nothing usable: every row is reported by the caller
    covered, last = sum(b - a for a, b, _ in spans), max(b for _, b, _ in spans)
    characters = sum(n for _, _, n in spans)
    fits = []
    for unit, scale in (("seconds", 1.0), ("milliseconds", 1000.0)):
        if scale != 1.0 and any(v != int(v) for a, b, _ in spans for v in (a, b)):
            continue
        if duration_s is not None and last / scale > duration_s + END_SLACK_S:
            continue
        if covered > 0 and 0.1 <= characters * scale / covered <= 60:
            fits.append((unit, scale))
    if len(fits) != 1:
        raise EngineError("IMPORT_AMBIGUOUS_UNIT", "this list does not say whether its times are seconds or milliseconds, "
                          "and they fit neither the amount of text nor the recording clearly; put it into "
                          '{"segments": [...]} with times in seconds')
    reading.warnings.append(f"the times were read as {fits[0][0]} (concluded from the text and the times, not stated)")
    return fits[0][1]


def _joined(parts) -> str:
    return "".join("".join(parts).split())


def is_text(value: str) -> bool:
    """False for half of a surrogate pair, which JSON can carry but no UTF-8 file can hold."""
    return not any("\ud800" <= c <= "\udfff" for c in value)


def _read_json(text: str, reading: _Reading, duration_s: float | None) -> None:
    """Three shapes: whisper.cpp (`transcription`, offsets in ms), OpenAI whisper (`segments`, seconds) and a bare list
    or lines of segments (ffmpeg's whisper filter and others), whose unit has to be concluded."""
    lines = [l for l in text.split("\n") if l.strip()]
    try:
        try:
            data = json.loads(text)
        except ValueError:
            data = [json.loads(l) for l in lines]
    except (ValueError, RecursionError) as exc:
        raise EngineError("IMPORT_MALFORMED", f"not valid JSON: {exc}") from exc
    if isinstance(data, dict) and "start" in data and "text" in data:
        data = [data]
    if isinstance(data, list) and data:
        rows, scale, times = data, _unit_scale(data, duration_s, reading), lambda r: (r.get("start"), r.get("end"))
    elif isinstance(data, dict) and isinstance(data.get("transcription"), list):
        rows, scale = data["transcription"], 1000.0

        def times(r):
            offsets = r.get("offsets")
            return (offsets.get("from"), offsets.get("to")) if isinstance(offsets, dict) else (None, None)
        result = data.get("result")
        reading.language = result.get("language") if isinstance(result, dict) else None
    elif isinstance(data, dict) and isinstance(data.get("segments"), list):
        rows, scale, times = data["segments"], 1.0, lambda r: (r.get("start"), r.get("end"))
        reading.language = data.get("language")
    else:
        raise EngineError("IMPORT_UNSUPPORTED", "this JSON is neither whisper, whisper.cpp nor ffmpeg whisper output")
    if reading.language is not None and not (isinstance(reading.language, str) and _LANGUAGE.match(reading.language)):
        reading.warnings.append(f"language {str(reading.language)[:20]!r} is not a language tag and was ignored")
        reading.language = None
    for n, row in enumerate(rows, 1):
        label = f"segment {n}"
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            reading.errors.append(f"{label}: no text")
            continue
        if not is_text(row["text"]):
            reading.errors.append(f"{label}: the text contains a broken character (half of a surrogate pair)")
            continue
        start, end = (_number(v, scale) for v in times(row))
        if start is None or end is None:
            reading.errors.append(f"{label}: no usable start and end time")
            continue
        words = None
        if scale == 1.0 and row.get("words"):
            try:
                words = tuple(Word(w["word"], w["start"], w["end"], w.get("probability")) for w in row["words"])
                TranscriptSegment("check", start, end, row["text"], words=words)
                if _joined(w.text for w in words) != _joined(row["text"]):
                    raise MediaAnalysisError("the words are not the words of the segment")
            except (MediaAnalysisError, KeyError, TypeError, AttributeError, OverflowError):
                words = None
                reading.warnings.append(f"{label}: unusable word times were dropped")
        reading.cues.append((label, start, end, row["text"], words))


def import_transcript(path: str | Path, media_id: str, duration_s: float | None = None, language: str | None = None,
                      *, fmt: str | None = None) -> Transcript:
    """Read a transcript file. `language` is what the caller says it is; `segment.language` only what the file says.

    Errors (IMPORT_...) refuse the whole file and list every problem: malformed cues, an end before its start, times
    beyond `duration_s`, cues out of order. Overlaps, zero-length and empty cues are warnings in `provenance.notes`."""
    p = Path(path)
    fmt = fmt or FORMATS.get(p.suffix.lower())
    if fmt not in FORMATS.values():
        raise EngineError("IMPORT_UNSUPPORTED", f"{p.name}: only .srt, .vtt and .json can be imported")
    if not media_id:
        raise EngineError("BAD_SETTING", "media_id must not be empty")
    if language is not None and not _LANGUAGE.match(language):
        raise EngineError("BAD_SETTING", f"{language!r} is not a language tag such as 'hr'")
    if duration_s is not None and (_number(duration_s) is None or duration_s <= 0):
        raise EngineError("BAD_SETTING", "duration_s must be a positive number")
    try:
        with open(p, "rb") as fh:
            data = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise EngineError("IMPORT_UNREADABLE", f"cannot read {p.name}: {exc.strerror}") from exc
    text, reading = _decode(data, p.name), _Reading()
    if fmt == "srt":
        _read_captions(text, _SRT_TIMING, reading)
    elif fmt == "vtt":
        _read_vtt(text, reading)
    else:
        _read_json(text, reading, duration_s)

    kept, previous = [], None
    for label, start, end, body, words in reading.cues:
        if start < 0 or end < start:
            reading.errors.append(f"{label}: impossible times {start:g} to {end:g} s")
            continue
        if duration_s is not None and end > duration_s + END_SLACK_S:
            reading.errors.append(f"{label}: ends at {end:g} s, after the recording ({duration_s:g} s)")
            continue
        if not body.strip():
            reading.warnings.append(f"{label}: empty cue skipped")
            continue
        if previous:
            if (start, end) < previous[:2]:
                reading.errors.append(f"{label}: starts before the cue in front of it")
                continue
            if start < previous[1] - 0.001:
                reading.warnings.append(f"{label}: overlaps the cue before it by {previous[1] - start:.3f} s")
        if start == end:
            reading.warnings.append(f"{label}: has no duration")
        previous = (start, end)
        kept.append(TranscriptSegment(media_id, start, end, body, language=reading.language, words=words))
    if reading.errors:
        shown = "; ".join(reading.errors[:20])
        rest = f"; and {len(reading.errors) - 20} more" if len(reading.errors) > 20 else ""
        raise EngineError("IMPORT_MALFORMED", f"{p.name} was not imported: {shown}{rest}")
    if not kept:
        raise EngineError("IMPORT_EMPTY", f"{p.name} contains no text")
    if any(unicodedata.normalize("NFC", s.text) != s.text for s in kept):
        reading.warnings.append("some letters are stored in decomposed Unicode form (kept as they are)")
    notes = "imported, unverified; who or what wrote this wording is not known here"
    if reading.warnings:
        notes += f". {len(reading.warnings)} warning(s): " + "; ".join(reading.warnings)
    provenance = Provenance(f"imported-{fmt}", "1", "deterministic",      # the reading is deterministic, not the wording
                            {"language": language, "source_file": p.name, "source_sha256": hashlib.sha256(data).hexdigest()},
                            notes=notes)
    return Transcript(media_id, tuple(kept), provenance, language, duration_s=duration_s,
                      word_timestamps="engine" if any(s.words for s in kept) else "none")


# ------------------------------------------------------------------------ export
def _stamp(seconds: float, separator: str) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}{separator}{ms % 1000:03d}"


def _exportable(s: TranscriptSegment) -> str:
    if any(not line.strip() for line in s.text.split("\n")) or "\r" in s.text:
        raise EngineError("EXPORT_TEXT", f"the text at {s.start_s:g} s has an empty line, which ends a caption")
    return s.text


def to_srt(transcript: Transcript) -> str:
    for s in transcript.segments:
        if _TIMING_IN_TEXT.search(s.text):
            raise EngineError("EXPORT_TEXT", f"the text at {s.start_s:g} s looks like a timing line, which SRT cannot hold")
    return "\n".join(f"{n}\n{_stamp(s.start_s, ',')} --> {_stamp(s.end_s, ',')}\n{_exportable(s)}\n"
                     for n, s in enumerate(transcript.segments, 1))


def to_vtt(transcript: Transcript) -> str:
    head = f"WEBVTT\n\nNOTE unverified transcript from {transcript.provenance.engine}; check it against the recording\n"
    return head + "".join(f"\n{_stamp(s.start_s, '.')} --> {_stamp(s.end_s, '.')}\n"
                          f"{html.escape(_exportable(s), quote=False)}\n" for s in transcript.segments)


def export_transcript(transcript: Transcript, path: str | Path) -> Path:
    """Write .srt or .vtt (UTF-8). An existing file is never replaced: it may hold a person's corrections."""
    p = Path(path)
    render = {".srt": to_srt, ".vtt": to_vtt}.get(p.suffix.lower())
    if render is None:
        raise EngineError("EXPORT_UNSUPPORTED", f"{p.name}: only .srt and .vtt can be written")
    text = render(transcript)
    try:
        with open(p, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except FileExistsError as exc:
        raise EngineError("EXPORT_EXISTS", f"{p.name} already exists and is not replaced") from exc
    except OSError as exc:
        raise EngineError("EXPORT_FAILED", f"cannot write {p.name}: {exc.strerror}") from exc
    return p
