"""Speech recognition with the `whisper` audio filter of a local ffmpeg build (whisper.cpp).

Why one ffmpeg process per chunk: the filter itself cuts at a fixed queue length, also inside a word. Each chunk planned
by `chunking` is decoded alone, so its times are relative to a start we know exactly.

The filter hides failures: an unknown language is only logged and English is used, and a failed recognition still ends with
exit code 0. So the language is checked here first, and the log is read for errors and for how much audio was processed.

It gives segment times only. Word times are not available and are not invented.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import time
from dataclasses import dataclass
from pathlib import Path

from media_analysis.audio_analysis import analyze_wav
from media_analysis.models import MediaRef
from media_analysis.proxies import find_ffmpeg
from media_analysis.transcription import (ProviderCapabilities, Transcript, TranscriptionRequest, TranscriptSegment,
                                          run_transcription)

from .chunking import Chunk, plan_chunks
from .errors import EngineError
from .process import Runner, default_runner
from .subtitles import is_text

ADAPTER_VERSION = "1"
_GGML_MAGIC = 0x67676D6C
_VOCAB_ENGLISH_ONLY, _VOCAB_MULTILINGUAL, _VOCAB_V3 = 51864, 51865, 51866
WHISPER_LANGUAGES = tuple(
    "en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur hr bg lt la mi ml "
    "cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si km sn yo so af oc ka be tg sd gu am "
    "yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln ha ba jw su".split())
SAMPLE_RATE = 16000
COVERAGE_TOLERANCE_S = 0.25

_PASS_RE = re.compile(r"run transcription at (\d+) ms, (\d+)/\d+ samples")
_LANGUAGE_RE = re.compile(r"auto-detected language: ([a-z]{2,3}) \(p = ([0-9.]+)\)")
_SPOKEN_LOG_RE = re.compile(r"^\[[^\]]*\]\s+\[\d+-\d+[^\]]*\]:.*$", re.M)     # debug lines that repeat the spoken text
_RAW_LINE_RE = re.compile(r'^\{"start":(-?\d+),"end":(-?\d+),"text":"(.*)"\}$')
_FAILURES = ("failed to process audio", "failed to encode", "failed to decode", "failed to compute", "unknown language",
             "input is too short")


@dataclass(frozen=True)
class ModelInfo:
    file_name: str
    sha256: str
    size: int
    languages: tuple[str, ...]


def read_model_info(path: str | Path) -> ModelInfo:
    """Check that `path` is a whisper.cpp (ggml) speech model and identify its exact bytes."""
    p = Path(path)
    if not p.is_file():
        raise EngineError("MODEL_MISSING", f"model file {p.name!r} was not found at the configured path")
    if not str(p.resolve()).isascii():
        raise EngineError("MODEL_PATH_UNSUPPORTED", "whisper.cpp in this ffmpeg cannot open a path with non-ASCII "
                          "letters on Windows; move the model to a folder with a plain path")
    digest = hashlib.sha256()
    try:
        with open(p, "rb") as fh:
            head = fh.read(8)
            digest.update(head)
            while block := fh.read(1 << 20):
                digest.update(block)
    except OSError as exc:
        raise EngineError("MODEL_UNREADABLE", f"cannot read model file {p.name!r}: {exc.strerror}") from exc
    magic, vocab = struct.unpack("<II", head) if len(head) == 8 else (0, 0)
    languages = {_VOCAB_ENGLISH_ONLY: ("en",), _VOCAB_MULTILINGUAL: WHISPER_LANGUAGES,
                 _VOCAB_V3: WHISPER_LANGUAGES + ("yue",)}.get(vocab)
    if magic != _GGML_MAGIC or languages is None:
        raise EngineError("MODEL_INVALID", f"{p.name!r} is not a whisper.cpp speech model")
    return ModelInfo(p.name, digest.hexdigest(), p.stat().st_size, languages)


def escape_filter_value(value: str) -> str:
    """Escape an option value inside a filter graph. ffmpeg unescapes twice: first the graph, then the option list."""
    option = value.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    return "".join("\\" + c if c in "\\'[],;" else c for c in option)


def parse_output(text: str) -> list[tuple[int, int, str]]:
    """(start_ms, end_ms, text) per line. The filter's JSON may hold unescaped quotes, so such a line is read by shape."""
    rows = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            row = (d["start"], d["end"], d["text"])
        except (ValueError, KeyError, TypeError, RecursionError):
            m = _RAW_LINE_RE.match(line)
            if not m:
                raise EngineError("ENGINE_BAD_OUTPUT", f"unreadable output line {line[:80]!r}") from None
            row = (int(m[1]), int(m[2]), m[3])
        if type(row[0]) is not int or type(row[1]) is not int or not isinstance(row[2], str):
            raise EngineError("ENGINE_BAD_OUTPUT", f"unexpected value types in output line {line[:80]!r}")
        if not is_text(row[2]):
            raise EngineError("ENGINE_BAD_OUTPUT", f"broken character in output line {line[:80]!r}")
        if row[0] < 0 or row[1] < row[0] or (rows and row[0] < rows[-1][0]):
            raise EngineError("ENGINE_BAD_OUTPUT", f"impossible times in output line {line[:80]!r}")
        rows.append(row)
    return rows


class FfmpegWhisperProvider:
    """A media_analysis `TranscriptionProvider`. `last_run` describes the latest `transcribe` call: chunks, warnings,
    runtime and peak memory. Warnings mark places a reviewer should listen to; nothing is removed because of them."""
    name = "ffmpeg-whisper"
    kind = "ml"

    def __init__(self, model_path: str | Path, language: str = "auto", *, max_chunk_s: float = 28.0,
                 isolate_quiet_s: float | None = 3.0, use_gpu: bool = False, chunk_timeout_s: float = 900.0,
                 ffmpeg: str | None = None, runner: Runner = default_runner):
        if language != "auto" and language.split("-")[0].lower() not in WHISPER_LANGUAGES + ("yue",):
            raise EngineError("LANGUAGE_UNSUPPORTED", f"Whisper has no language {language!r}")
        if chunk_timeout_s <= 0:
            raise EngineError("BAD_SETTING", "chunk_timeout_s must be positive")
        self.model_path, self.language = Path(model_path), language
        self.max_chunk_s, self.isolate_quiet_s = max_chunk_s, isolate_quiet_s
        self.use_gpu, self.chunk_timeout_s = bool(use_gpu), chunk_timeout_s
        self._ffmpeg, self._runner = ffmpeg, runner
        self._model_cache: tuple | None = None
        self._ffmpeg_cache: str | None = None
        self.last_run: dict | None = None

    # ------------------------------------------------------------ what is there
    def _model(self) -> ModelInfo:
        try:
            st = self.model_path.stat()
            key = (st.st_size, st.st_mtime_ns)
        except OSError:
            key = None
        if key is None or self._model_cache is None or self._model_cache[0] != key:
            self._model_cache = (key, read_model_info(self.model_path))
        return self._model_cache[1]

    def _ffmpeg_path(self) -> str:
        path = find_ffmpeg(self._ffmpeg)
        if not path:
            raise EngineError("FFMPEG_MISSING", "ffmpeg was not found (install it or set CREATOR_FFMPEG)")
        return path

    def _ffmpeg_version(self) -> str:
        """The version of an ffmpeg that has the filter; raises when it is absent."""
        if self._ffmpeg_cache is None:
            exe = self._ffmpeg_path()
            helped = self._runner([exe, "-hide_banner", "-h", "filter=whisper"], 60)
            if b"whisper AVOptions" not in helped.stdout + helped.stderr:
                raise EngineError("FILTER_MISSING", "this ffmpeg was built without the 'whisper' filter")
            shown = self._runner([exe, "-version"], 60)
            m = re.match(rb"ffmpeg version (\S+)", shown.stdout)
            self._ffmpeg_cache = m[1].decode("ascii", "replace") if m else "unknown"
        return self._ffmpeg_cache

    @property
    def version(self) -> str:
        """Everything that decides the wording. It is part of the provenance and of the transcript id, so results of
        two models never share a file. Readable without a model, because the pipeline names its operation first."""
        try:
            model = self._model()
            identity = f"{model.file_name}+sha256-{model.sha256}"
            ffmpeg = self._ffmpeg_version()
        except EngineError as exc:
            return f"{ADAPTER_VERSION}+unavailable-{exc.code}"
        quiet = "off" if self.isolate_quiet_s is None else f"{self.isolate_quiet_s:g}"
        return (f"{ADAPTER_VERSION}+ffmpeg-{ffmpeg}+{identity}+lang-{self.language}+chunk-{self.max_chunk_s:g}"
                f"+quiet-{quiet}+gpu-{int(self.use_gpu)}")

    def settings(self) -> dict:
        model = self._model()
        return {"model_file": model.file_name, "model_sha256": model.sha256, "ffmpeg": self._ffmpeg_version(),
                "default_language": self.language, "max_chunk_s": self.max_chunk_s,
                "isolate_quiet_s": self.isolate_quiet_s, "use_gpu": self.use_gpu}

    def capabilities(self) -> ProviderCapabilities:
        try:
            model = self._model()
            self._ffmpeg_version()
            self._check_language(self.language, model)
        except EngineError as exc:
            return ProviderCapabilities(available=False, reason=str(exc))
        return ProviderCapabilities(True, None, model.languages, (), word_timestamps=False, speaker_labels=False)

    @staticmethod
    def _check_language(language: str, model: ModelInfo) -> str:
        code = language.split("-")[0].lower()
        if code != "auto" and code not in model.languages:
            raise EngineError("LANGUAGE_UNSUPPORTED", f"model {model.file_name!r} does not support {language!r}")
        return code

    # ------------------------------------------------------------- recognition
    def transcribe(self, request: TranscriptionRequest) -> list[TranscriptSegment]:
        self.last_run = None
        started = time.monotonic()
        model = self._model()
        self._ffmpeg_version()
        language = self._check_language(request.language or self.language, model)
        actual = self.settings()
        for key, value in request.settings.items():       # settings are stamped into the provenance: never let them lie
            if key not in actual or actual[key] != value:
                raise EngineError("BAD_SETTING", f"request setting {key!r} is not what this provider runs with")
        analysis = analyze_wav(request.audio_path, request.media.media_id)
        if analysis.duration_s < 0.2:
            raise EngineError("AUDIO_TOO_SHORT", f"{analysis.duration_s:.3f} s of audio is too short to recognise")
        quiet = [(g.start_s, g.end_s) for g in analysis.gaps]
        sound = [(r.start_s, r.end_s) for r in analysis.regions if r.state == "above_threshold"]
        segments: list[TranscriptSegment] = []
        warnings: list[dict] = []
        peak, chunk_rows = None, []
        chunks = plan_chunks(analysis, self.max_chunk_s, self.isolate_quiet_s)
        for chunk in chunks:
            found, notes, memory = self._run_chunk(request, chunk, language)
            segments += found
            warnings += notes + _without_text(chunk, found, sound)
            peak = max(filter(None, (peak, memory)), default=None)
            chunk_rows.append({"start_s": chunk.start_s, "end_s": chunk.end_s, "kind": chunk.kind,
                               "end_cut": chunk.end_cut, "segments": len(found)})
        if not segments:
            raise EngineError("EMPTY_OUTPUT", "the engine returned no text for the whole recording "
                              "(no recognisable speech, or the wrong audio)")
        warnings += _suspicious(segments, quiet)
        runtime = time.monotonic() - started
        self.last_run = {"engine": self.name, "version": self.version, "language": language,
                         "audio_s": analysis.duration_s, "runtime_s": round(runtime, 3),
                         "real_time_factor": round(runtime / analysis.duration_s, 4), "peak_memory_bytes": peak,
                         "chunks": chunk_rows, "warnings": sorted(warnings, key=lambda w: w["start_s"])}
        return segments

    def _argv(self, audio: str, chunk: Chunk, language: str) -> list[str]:
        options = {"model": escape_filter_value(self.model_path.resolve().as_posix()), "language": language,
                   "queue": str(int(self.max_chunk_s) + 2),      # longer than any chunk: the filter must never cut
                   "use_gpu": str(int(self.use_gpu)), "format": "json", "destination": "-"}
        graph = "whisper=" + ":".join(f"{k}={v}" for k, v in options.items())
        # debug level: the only place where the detected language is reported
        return [self._ffmpeg_path(), "-hide_banner", "-nostdin", "-nostats", "-v", "debug", "-ss", f"{chunk.start_s:.3f}",
                "-t", f"{chunk.duration_s:.3f}", "-i", str(Path(audio).resolve()), "-vn", "-ac", "1", "-af", graph,
                "-f", "null", "-"]

    def _run_chunk(self, request: TranscriptionRequest, chunk: Chunk, language: str):
        where = f"at {chunk.start_s:.1f}-{chunk.end_s:.1f} s"
        result = self._runner(self._argv(request.audio_path, chunk, language), self.chunk_timeout_s)
        log = _SPOKEN_LOG_RE.sub("", result.stderr.decode("utf-8", "replace"))
        if result.returncode != 0:
            code = "MODEL_LOAD_FAILED" if "Failed to initialize whisper context" in log else "ENGINE_FAILED"
            raise EngineError(code, f"ffmpeg ended with exit code {result.returncode} {where}: {_last_error(log)}")
        failed = next((f for f in _FAILURES if f in log.lower()), None)
        if failed:
            raise EngineError("ENGINE_FAILED", f"the whisper filter reported {failed!r} {where} (with exit code 0)")
        passes = {int(m[1]): int(m[2]) for m in _PASS_RE.finditer(log)}
        processed = sum(passes.values()) / SAMPLE_RATE
        if abs(processed - chunk.duration_s) > COVERAGE_TOLERANCE_S:
            raise EngineError("AUDIO_NOT_PROCESSED", f"the filter reports {processed:.2f} s of audio instead of "
                              f"{chunk.duration_s:.2f} s {where}; text would be missing")
        try:
            output = result.stdout.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EngineError("ENGINE_BAD_OUTPUT", f"output is not valid UTF-8 {where}") from exc

        detected = _LANGUAGE_RE.search(log) if language == "auto" else None
        warnings = []
        if chunk.end_cut == "forced":
            warnings.append(_warning("CUT_WITHOUT_PAUSE", chunk.end_s, chunk.end_s,
                                     "no pause to cut at: a word may be damaged here"))
        segments = []
        for start_ms, end_ms, text in parse_output(output):
            if not text.strip():
                continue
            start, end = chunk.start_s + start_ms / 1000, chunk.start_s + end_ms / 1000
            if end > chunk.end_s:               # Whisper pads to 30 s and may place an end after the audio
                if end > chunk.end_s + 0.1:
                    warnings.append(_warning("TIME_CLAMPED", min(start, chunk.end_s), chunk.end_s,
                                             "the engine placed this text beyond the end of its audio", text))
                start, end = min(start, chunk.end_s), chunk.end_s
            if end - start < 0.02:
                warnings.append(_warning("ZERO_LENGTH", start, end, "the engine gave this text no duration", text))
            segments.append(TranscriptSegment(
                request.media.media_id, round(start, 3), round(end, 3), text,
                language=detected[1] if detected else None,       # only what the engine detected, never our hint
                language_confidence=min(1.0, float(detected[2])) if detected else None))
        return segments, warnings, result.peak_memory_bytes


def _warning(code: str, start: float, end: float, message: str, text: str | None = None) -> dict:
    return {"code": code, "start_s": round(start, 3), "end_s": round(end, 3), "message": message, "text": text}


def _last_error(log: str) -> str:
    """The most telling log lines, without the prefix and without local folders."""
    lines = [re.sub(r"^\[[^\]]*\]\s*", "", l).strip() for l in log.splitlines()]
    telling = [l for l in lines if re.search(r"error|fail|bad magic|invalid model", l, re.I)]
    text = " | ".join(telling[:3] or lines[-2:])
    return re.sub(r"[A-Za-z]:[\\/][^'\"|]*[\\/]", "", text)[:300]


def _without_text(chunk: Chunk, segments: list[TranscriptSegment], sound: list[tuple[float, float]]) -> list[dict]:
    """Places where the recording is not quiet but nothing was written: speech may be missing from the transcript.
    A chunk without any text always counts; between texts only 3 s of sound or more, as Whisper's times are not exact."""
    edges = [chunk.start_s] + [t for s in segments for t in (s.start_s, s.end_s)] + [chunk.end_s]
    minimum = 3.0 if segments else 0.2
    out, reached = [], chunk.start_s
    for a, b in zip(edges[::2], edges[1::2]):
        a = reached = max(reached, a)
        heard = [(max(a, x), min(b, y)) for x, y in sound if min(b, y) > max(a, x)]
        if sum(y - x for x, y in heard) >= minimum:
            out.append(_warning("SOUND_WITHOUT_TEXT", heard[0][0], heard[-1][1],
                                "there is sound here but the engine wrote nothing: speech may be missing"))
    return out


def _suspicious(segments: list[TranscriptSegment], quiet: list[tuple[float, float]]) -> list[dict]:
    """Known Whisper faults that can be seen without knowing the truth."""
    out = []
    for s in segments:
        if any(a <= s.start_s and s.end_s <= b for a, b in quiet):
            out.append(_warning("TEXT_IN_QUIET", s.start_s, s.end_s,
                                "text where the level is quiet: possibly invented, or very quiet speech", s.text))
        if re.fullmatch(r"\s*(?:\[[^\]]*\]|\([^)]*\)|♪[^♪]*♪?)\s*", s.text):
            out.append(_warning("SOUND_LABEL", s.start_s, s.end_s,
                                "a description of a sound (or an invented one), not spoken words", s.text))
    run = 1
    for prev, cur in zip(segments, segments[1:]):
        run = run + 1 if cur.text.strip() == prev.text.strip() else 1
        if run == 3:
            out.append(_warning("REPEATED_TEXT", cur.start_s, cur.end_s,
                                "the same text three times in a row: possibly a recognition loop", cur.text))
    return out


def transcribe_wav(provider: FfmpegWhisperProvider, wav_path: str | Path, media_id: str, *,
                   language: str | None = None) -> Transcript:
    """Recognise one PCM WAV outside a video project, with the provider's settings written into the provenance."""
    caps = provider.capabilities()
    if not caps.available:
        raise EngineError(caps.reason.split(":", 1)[0], caps.reason.split(": ", 1)[1])
    path = Path(wav_path)
    if not path.is_file():
        raise EngineError("AUDIO_MISSING", f"audio file {path.name!r} was not found")
    duration = _wav_duration(path)
    if language is None and provider.language != "auto":
        language = provider.language              # so that the provenance names it under "language" too
    return run_transcription(provider, TranscriptionRequest(MediaRef(media_id, str(path), duration_s=duration),
                                                            str(path), language, provider.settings()))


def _wav_duration(path: Path) -> float:
    import wave
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, OSError, ZeroDivisionError) as exc:
        raise EngineError("AUDIO_INVALID", f"{path.name!r} is not a PCM WAV file: {exc}") from exc
