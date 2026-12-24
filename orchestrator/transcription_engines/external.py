"""A speech engine that lives in another project, run as its own program and spoken to in JSON (ENGINE_PROTOCOL.md).

CreatorStudio imports nothing from the engine: its Python version, packages and models stay on its side of the process
boundary. A small engine file says how to start it. Everything it answers is checked before it becomes a transcript.
"""
from __future__ import annotations

import json
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

from media_analysis.models import MediaAnalysisError
from media_analysis.transcription import (LanguageSpan, ProviderCapabilities, TranscriptionRequest, TranscriptSegment, Word)

from .errors import EngineError
from .process import Runner, default_runner

PROTOCOL = "creatorstudio-transcription/1"
MAX_ANSWER_BYTES = 64 * 2**20
OVERRUN_S = 0.25                    # times may pass the end of the audio by this much (rounding), and are then cut to it
_CODE = re.compile(r"[A-Z][A-Z0-9_]{2,40}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}")
_SECRET_NAME = re.compile(r"key|token|secret|pass|pwd|credential|auth|bearer|cookie|login|user", re.I)
# a value that must not reach a transcript: a path on this computer, an address with a login, a credential by its shape
_PRIVATE = re.compile(r"(?:^|[\s\"'=+(:,;|])[A-Za-z]:[\\/]|(?:^|[\s\"'=+(,;|])(?:\\\\|~?/\S|~\\)|file:|://[^/\s]*@|\b(?:bearer|basic)\s+\S|\b(?:(?:sk|pk)[-_]\w{4}|(?:ghp|gho|hf)_[A-Za-z0-9]{16}|xox[a-z]-\w{4})", re.I)
_SEGMENT_KEYS = {"start_s", "end_s", "text", "language", "variety", "language_confidence", "confidence", "speaker_id", "words",
                 "language_spans"}
_WORD_KEYS = {"text", "start_s", "end_s", "confidence"}
_CAPABILITY_KEYS = {"protocol", "version", "available", "reason", "synthetic", "languages", "varieties", "word_timestamps", "speaker_labels"}
_RESULT_KEYS = {"protocol", "version", "segments", "warnings"}


@dataclass(frozen=True)
class EngineFile:
    """What CreatorStudio must know to start an engine. No credentials: an engine that needs one reads it itself."""
    name: str
    command: tuple[str, ...]
    options: Mapping = field(default_factory=dict)      # passed to the engine as they are, and part of the provenance
    timeout_s: float = 3600.0
    capabilities_timeout_s: float = 60.0


def load_engine_file(path: str | Path) -> EngineFile:
    path = Path(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise EngineError("ENGINE_FILE_MISSING", f"cannot read the engine file {path.name!r}") from exc
    except ValueError as exc:
        raise EngineError("ENGINE_FILE_INVALID", f"{path.name!r} is not JSON: {exc}") from exc
    bad = lambda why: EngineError("ENGINE_FILE_INVALID", f"{path.name!r}: {why}")
    if not isinstance(d, dict) or d.get("protocol") != PROTOCOL:
        raise bad(f"\"protocol\" must be {PROTOCOL!r}")
    unknown = set(d) - {"protocol", "name", "command", "options", "timeout_s", "capabilities_timeout_s"}
    if unknown:
        raise bad(f"unknown fields {sorted(unknown)}")
    if not isinstance(d.get("name"), str) or not _NAME.fullmatch(d["name"]):
        raise bad("\"name\" needs letters, digits, '.', '_' and '-' only")
    command = d.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(x, str) and x and "\0" not in x for x in command):
        raise bad("\"command\" must be a list: the program and its arguments")
    options = d.get("options", {})
    if not isinstance(options, dict) or not all(isinstance(v, (str, int, float, bool)) for v in options.values()):
        raise bad("\"options\" must map names to text, numbers or true/false")
    if any(_SECRET_NAME.search(k) for k in options) or any(_PRIVATE.search(str(v)) for v in options.values()):
        raise bad("options are written into every transcript: keep credentials, logins and local paths in the engine's own "
                  "configuration or in \"command\"")
    for key in ("timeout_s", "capabilities_timeout_s"):
        if key in d and (type(d[key]) not in (int, float) or not 0 < d[key] <= 86400):
            raise bad(f"\"{key}\" must be a number of seconds up to 86400")
    return EngineFile(d["name"], tuple(command), options, d.get("timeout_s", 3600.0), d.get("capabilities_timeout_s", 60.0))


class ExternalProvider:
    """A `TranscriptionProvider` for any program that follows ENGINE_PROTOCOL.md."""

    def __init__(self, engine: EngineFile, *, runner: Runner = default_runner):
        self.engine, self._runner = engine, runner
        self.name = engine.name
        self._found: dict | None = None
        self.last_run: dict | None = None

    # ------------------------------------------------------------- talking to the program
    def _ask(self, arguments: Sequence[str], timeout_s: float) -> dict:
        try:
            result = self._runner([*self.engine.command, *arguments], timeout_s)
        except EngineError as exc:
            if exc.code == "FFMPEG_NOT_STARTED":
                raise EngineError("ENGINE_NOT_STARTED", f"engine {self.name!r} could not be started; "
                                  "check \"command\" in its engine file") from exc
            raise
        if len(result.stdout) > MAX_ANSWER_BYTES:
            raise EngineError("ENGINE_ANSWER_INVALID", f"the answer is larger than {MAX_ANSWER_BYTES} bytes")
        try:
            answer = json.loads(result.stdout.decode("utf-8-sig"), parse_constant=_no_constant)
        except (ValueError, RecursionError) as exc:
            if result.returncode:
                raise EngineError("ENGINE_FAILED", f"engine {self.name!r} ended with exit code {result.returncode} "
                                  "and no readable answer; see the engine's own log") from exc
            raise EngineError("ENGINE_ANSWER_INVALID", f"engine {self.name!r} did not answer with JSON in UTF-8") from exc
        if not isinstance(answer, dict) or answer.get("protocol") != PROTOCOL:
            raise EngineError("ENGINE_PROTOCOL_MISMATCH", f"engine {self.name!r} does not speak {PROTOCOL}")
        error = answer.get("error")
        if error is not None:
            code = error.get("code") if isinstance(error, dict) else None
            text = str(error.get("message", ""))[:500] if isinstance(error, dict) else "no details"
            raise EngineError(code if isinstance(code, str) and _CODE.fullmatch(code) else "ENGINE_FAILED",
                              f"engine {self.name!r}: {text}")
        if result.returncode:
            raise EngineError("ENGINE_FAILED", f"engine {self.name!r} ended with exit code {result.returncode}")
        return {**answer, "_peak": result.peak_memory_bytes}

    def _capabilities(self) -> dict:
        if self._found is None:
            a = self._ask(["capabilities"], self.engine.capabilities_timeout_s)
            _only(a, _CAPABILITY_KEYS, "capabilities")
            lists = all(isinstance(a.get(k, []), list) and all(isinstance(x, str) and x for x in a.get(k, []))
                        for k in ("languages", "varieties"))
            flags = all(isinstance(a.get(k, False), bool) for k in ("word_timestamps", "speaker_labels", "synthetic"))
            if a.get("available") is False:
                raise EngineError("ENGINE_UNAVAILABLE", str(a.get("reason") or "no reason given")[:500])
            if not isinstance(a.get("available"), bool) or not lists or not flags or not isinstance(a.get("version"), str) \
                    or not a["version"].strip():
                raise EngineError("ENGINE_ANSWER_INVALID", f"engine {self.name!r} gave incomplete or wrong capabilities")
            if _PRIVATE.search(a["version"]):
                raise EngineError("ENGINE_ANSWER_INVALID", "\"version\" is written into every transcript and holds a local path or a login")
            self._found = a
        return self._found

    # ------------------------------------------------------------- TranscriptionProvider
    @property
    def kind(self) -> str:
        """A stand-in must say that it is one ("synthetic": true); its transcripts are then marked as not real."""
        try:
            return "synthetic_fixture" if self._capabilities().get("synthetic") is True else "ml"
        except EngineError:
            return "ml"

    @property
    def version(self) -> str:
        """The engine's own version and its options, so transcripts of two settings are never mistaken for each other."""
        try:
            found = self._capabilities()["version"].strip()
        except EngineError as exc:
            return f"unavailable-{exc.code}"
        options = "".join(f"+{k}-{self.engine.options[k]}" for k in sorted(self.engine.options))
        return found + options

    def settings(self) -> dict:
        return {"protocol": PROTOCOL, **{f"option_{k}": v for k, v in sorted(self.engine.options.items())}}

    def capabilities(self) -> ProviderCapabilities:
        try:
            a = self._capabilities()
        except EngineError as exc:
            return ProviderCapabilities(available=False, reason=str(exc))
        return ProviderCapabilities(True, None, tuple(a.get("languages", ())), tuple(a.get("varieties", ())),
                                    a.get("word_timestamps", False), a.get("speaker_labels", False))

    def transcribe(self, request: TranscriptionRequest) -> list[TranscriptSegment]:
        self.last_run = None
        actual = self.settings()
        for key, value in request.settings.items():
            if key not in actual or actual[key] != value:
                raise EngineError("BAD_SETTING", f"request setting {key!r} is not what this engine runs with")
        caps = self.capabilities()
        if not caps.available:
            raise EngineError(*(caps.reason or "ENGINE_UNAVAILABLE: no reason").split(": ", 1))
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="cs-engine-") as folder:
            ask = Path(folder) / "request.json"
            ask.write_text(json.dumps({
                "protocol": PROTOCOL, "audio_path": str(Path(request.audio_path).resolve()), "media_id": request.media.media_id,
                "duration_s": request.media.duration_s, "language": request.language,
                "want": {"word_timestamps": caps.word_timestamps, "speaker_labels": caps.speaker_labels},
                "options": dict(self.engine.options)}, ensure_ascii=False), encoding="utf-8")
            answer = self._ask(["transcribe", "--request", str(ask)], self.engine.timeout_s)
        if answer.get("version") != self._capabilities()["version"]:
            raise EngineError("ENGINE_VERSION_CHANGED", f"engine {self.name!r} answered as version {answer.get('version')!r}, "
                              f"but announced {self._capabilities()['version']!r}")
        _only(answer, _RESULT_KEYS, "the answer")
        rows = answer.get("segments")
        if not isinstance(rows, list):
            raise EngineError("ENGINE_ANSWER_INVALID", "\"segments\" must be a list")
        segments = [self._segment(i, row, request) for i, row in enumerate(rows)]
        if any(b.start_s < a.start_s for a, b in zip(segments, segments[1:])):
            raise EngineError("ENGINE_ANSWER_INVALID", "segments are not in time order")
        if not segments:
            raise EngineError("EMPTY_OUTPUT", "the engine returned no text for the whole recording")
        runtime = time.monotonic() - started
        audio = request.media.duration_s
        warnings = [_warning(w) for w in answer.get("warnings", []) if isinstance(w, dict)] if isinstance(answer.get("warnings", []), list) else []
        warnings += [{"start_s": b.start_s, "code": "REPEATED_SEGMENT", "message": "covers the time of the text before it", "text": b.text}
                     for a, b in zip(segments, segments[1:]) if min(a.end_s, b.end_s) - b.start_s > 0.8 * (b.end_s - b.start_s)]
        self.last_run = {"engine": self.name, "version": self.version, "language": request.language, "audio_s": audio,
                         "runtime_s": round(runtime, 3), "real_time_factor": round(runtime / audio, 4) if audio else None,
                         "peak_memory_bytes": answer["_peak"],
                         "warnings": warnings}
        return segments

    def _segment(self, i: int, row, request: TranscriptionRequest) -> TranscriptSegment:
        where, end = f"segment {i}", request.media.duration_s
        if not isinstance(row, dict):
            raise EngineError("ENGINE_ANSWER_INVALID", f"{where} is not an object")
        _only(row, _SEGMENT_KEYS, where)
        if not isinstance(row.get("text"), str) or not row["text"].strip():
            raise EngineError("ENGINE_ANSWER_INVALID", f"{where} has no text")
        try:
            a, b = _range(row, end)
            words = None
            if row.get("words") is not None:
                for w in row["words"]:
                    _only(w, _WORD_KEYS, f"{where}, a word")
                words = tuple(Word(w["text"], *_range(w, end), _number(w.get("confidence"))) for w in row["words"])
                if " ".join(w.text.strip() for w in words) != " ".join(row["text"].split()):
                    raise ValueError("the words are not the words of the text")
                if any(y.start_s < x.start_s for x, y in zip(words, words[1:])) \
                        or any(w.start_s < a - 0.05 or w.end_s > b + 0.05 for w in words):
                    raise ValueError("word times are out of order or outside the segment")
            spans = None
            if row.get("language_spans") is not None:
                spans = tuple(LanguageSpan(s["start_char"], s["end_char"], s["language"]) for s in row["language_spans"])
            return TranscriptSegment(request.media.media_id, a, b, row["text"], _text(row.get("language")), _text(row.get("variety")),
                                     _number(row.get("language_confidence")), _number(row.get("confidence")),
                                     _text(row.get("speaker_id")), words, spans)
        except (MediaAnalysisError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise EngineError("ENGINE_ANSWER_INVALID", f"{where}: {type(exc).__name__} {exc}") from exc


def _only(row: Mapping, allowed: set, where: str) -> None:
    unknown = {str(k)[:40] for k in set(row) - allowed if not str(k).startswith("_")}
    if unknown:
        raise EngineError("ENGINE_ANSWER_INVALID", f"{where}: unknown fields {sorted(unknown)}")


def _warning(w: Mapping) -> dict:
    """An engine's own warning, without anything that looks like a local path or a login."""
    out = {k: v for k, v in w.items() if k in ("start_s", "end_s") and type(v) in (int, float)}
    return out | {k: "(left out: holds a path or a login)" if _PRIVATE.search(w[k]) else w[k][:300]
                  for k in ("code", "message", "text") if isinstance(w.get(k), str)}


def _no_constant(name: str):
    raise ValueError(f"{name} is not a JSON number")


def _number(value):
    if value is not None and type(value) not in (int, float):
        raise ValueError(f"{value!r} is not a number")
    return value


def _text(value):
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError(f"{value!r} is not a text")
    return value


def _range(row: Mapping, end: float | None) -> tuple[float, float]:
    a, b = _number(row["start_s"]), _number(row["end_s"])
    if a is None or b is None or a < 0 or b <= a:
        raise ValueError("times need 0 <= start_s < end_s")
    if end is not None and b > end:
        if b > end + OVERRUN_S or a >= end:
            raise ValueError(f"time {b} is after the end of the audio ({end})")
        b = end
    return float(a), float(b)


def discover(engines: Sequence) -> list[dict]:
    """What each configured engine can do now. An engine that cannot run is listed with its reason, never left out."""
    out = []
    for p in engines:
        c = p.capabilities()
        out.append({"name": p.name, "version": p.version, "available": c.available, "reason": c.reason,
                    "languages": list(c.languages), "varieties": list(c.varieties), "word_timestamps": c.word_timestamps,
                    "speaker_labels": c.speaker_labels})
    return out


def choose(engines: Sequence, language: str | None = None) -> tuple[object, list[str]]:
    """The first engine, in the user's order, that is available and speaks `language`; and why earlier ones were passed over.

    The caller must show the reasons: a fallback changes the quality of every later step."""
    passed: list[str] = []
    for p in engines:
        c = p.capabilities()
        known = {x.split("-")[0] for x in c.languages}
        if not c.available:
            passed.append(f"{p.name}: {c.reason}")
        elif language and "*" not in known and language.split("-")[0] not in known:
            passed.append(f"{p.name}: LANGUAGE_UNSUPPORTED: does not list {language!r}")
        else:
            return p, passed
    raise EngineError("NO_ENGINE", "no configured speech engine can be used: " + ("; ".join(passed) or "none is configured"))
