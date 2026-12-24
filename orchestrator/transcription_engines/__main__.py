"""Command line: `python -B -m transcription_engines transcribe|engines|import|evaluate ...` (run from `orchestrator/`)."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from media_analysis.models import MediaAnalysisError, atomic_write_json, read_json
from media_analysis.transcription import Transcript, load_transcript, save_transcript

from .errors import EngineError
from .external import ExternalProvider, discover, load_engine_file
from .evaluate import evaluate, format_table
from .ffmpeg_whisper import FfmpegWhisperProvider, transcribe_wav
from .subtitles import export_transcript, import_transcript, to_srt, to_vtt

TRANSCRIPT_SUFFIX, RUN_SUFFIX = ".transcript.json", ".run.json"


def _media_id(args, path: Path) -> str:
    value = args.media_id or re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem).strip("_")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise EngineError("BAD_SETTING", "give --media-id with letters, digits, '-' and '_' only")
    return value


def _store(transcript: Transcript, out: Path, run: dict | None = None) -> None:
    for render in (to_srt, to_vtt):                # a text these cannot hold must fail before anything is written
        render(transcript)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / transcript.transcript_id
    names = [Path(f"{stem}{s}") for s in (TRANSCRIPT_SUFFIX, RUN_SUFFIX, ".srt", ".vtt")]
    existing = [p.name for p in names if p.exists()]
    if existing:
        raise EngineError("OUTPUT_EXISTS", f"{existing[0]} already exists in the output folder and is not replaced")
    print(f"wrote {save_transcript(out, transcript)}")
    if run is not None:
        atomic_write_json(names[1], run)
    print(f"wrote {export_transcript(transcript, names[2])}\nwrote {export_transcript(transcript, names[3])}")


def _transcribe(args) -> int:
    wav = Path(args.wav)
    if args.engine:
        if args.gpu:
            raise EngineError("BAD_SETTING", "--gpu belongs to --model; an engine file has its own options")
        provider = ExternalProvider(load_engine_file(args.engine))
        language = None if args.language == "auto" else args.language
    else:
        provider, language = FfmpegWhisperProvider(args.model, args.language, use_gpu=args.gpu), None
    transcript = transcribe_wav(provider, wav, _media_id(args, wav), language=language)
    run = provider.last_run
    _store(transcript, Path(args.out), run)
    memory = f", peak memory {run['peak_memory_bytes'] / 2**20:.0f} MB" if run["peak_memory_bytes"] else ""
    print(f"{len(transcript.segments)} segments, unverified. {run['audio_s']:.1f} s of audio in {run['runtime_s']:.1f} s "
          f"(real-time factor {run['real_time_factor']:.3f}){memory}")
    for w in run["warnings"]:
        at = f"{w['start_s']:.1f} s " if type(w.get("start_s")) in (int, float) else ""
        print(f"  check {at}{w.get('code', '')}: {w.get('message', '')}" + (f": {w['text']!r}" if w.get("text") else ""))
    return 0


def _engines(args) -> int:
    rows = discover([ExternalProvider(load_engine_file(f)) for f in args.engine_file])
    for r in rows:
        if not r["available"]:
            print(f"{r['name']}: NOT AVAILABLE - {r['reason']}")
            continue
        extras = [t for t, on in (("word times", r["word_timestamps"]), ("speakers", r["speaker_labels"])) if on]
        print(f"{r['name']} {r['version']}: {', '.join(r['languages']) or 'no language listed'}"
              + (f" (varieties: {', '.join(r['varieties'])})" if r["varieties"] else "") + f"; {', '.join(extras) or 'segments only'}")
    return 0 if all(r["available"] for r in rows) else 1


def _import(args) -> int:
    source = Path(args.file)
    transcript = import_transcript(source, _media_id(args, source), args.duration, args.language)
    _store(transcript, Path(args.out))
    print(f"{len(transcript.segments)} segments. {transcript.provenance.notes}")
    return 0


def _load(path: str) -> Transcript:
    """A saved transcript, or any file the importer reads."""
    if not path.endswith(TRANSCRIPT_SUFFIX):
        return import_transcript(path, "evaluated")
    try:
        return load_transcript(path)
    except (KeyError, TypeError, AttributeError) as exc:      # load_transcript expects a file it wrote itself
        raise EngineError("BAD_TRANSCRIPT_FILE", f"{Path(path).name}: {type(exc).__name__} {exc}") from exc


def _load_run(path: str) -> dict:
    """Runtime, audio length and memory from the report that `transcribe` writes beside its transcript."""
    if not path.endswith(TRANSCRIPT_SUFFIX):
        return {}
    run_file = Path(path[:-len(TRANSCRIPT_SUFFIX)] + RUN_SUFFIX)
    if not run_file.is_file():
        return {}
    run = read_json(run_file)
    keys = ("audio_s", "runtime_s", "peak_memory_bytes")
    if not isinstance(run, dict) or any(type(run.get(k)) not in (int, float, type(None)) for k in keys):
        raise EngineError("BAD_RUN_FILE", f"{run_file.name} is not a run report")
    return {k: run.get(k) for k in keys}


def _evaluate(args) -> int:
    reference, results = _load(args.reference), []
    for item in args.hypothesis:
        name, sep, path = item.partition("=")
        if not sep or not name:
            raise EngineError("BAD_SETTING", f"--hypothesis needs name=file, got {item!r}")
        run = _load_run(path)
        extra = {"fillers": [f.strip() for f in args.fillers.split(",") if f.strip()]} if args.fillers else {}
        results.append(evaluate(reference, _load(path), name=name, audio_s=args.audio_duration or run.get("audio_s"),
                                runtime_s=run.get("runtime_s"), peak_memory_bytes=run.get("peak_memory_bytes"), **extra))
    print(format_table(results))
    if args.json:
        out = Path(args.json)
        if out.exists():
            raise EngineError("OUTPUT_EXISTS", f"{out.name} already exists and is not replaced")
        atomic_write_json(out, {"schema": "transcription_engines.evaluation/1", "reference": Path(args.reference).name,
                                "results": [r.to_dict() for r in results]})
        print(f"\nwrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transcription_engines", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    t = commands.add_parser("transcribe", help="recognise the speech in a PCM WAV file with a local whisper.cpp model")
    t.add_argument("wav")
    source = t.add_mutually_exclusive_group(required=True)
    source.add_argument("--model", help="a whisper.cpp model file (ggml-*.bin)")
    source.add_argument("--engine", help="the engine file of an engine from another project (ENGINE_PROTOCOL.md)")
    t.add_argument("--language", default="auto", help="for example hr or en; default: detected for every chunk")
    t.add_argument("--gpu", action="store_true", help="let whisper.cpp use the graphics card")
    e = commands.add_parser("engines", help="ask engines of other projects what they can do now")
    e.add_argument("engine_file", nargs="+")
    i = commands.add_parser("import", help="take over an SRT, WebVTT or whisper JSON file")
    i.add_argument("file")
    i.add_argument("--duration", type=float, help="length of the recording in seconds, to check the times")
    i.add_argument("--language")
    for p in (t, i):
        p.add_argument("--out", required=True, help="output folder; existing files are never replaced")
        p.add_argument("--media-id", help="default: from the file name")
    e = commands.add_parser("evaluate", help="measure transcripts against a known-correct one")
    e.add_argument("--reference", required=True, help="what was really said (.srt, .vtt, .json or .transcript.json)")
    e.add_argument("--hypothesis", required=True, action="append", metavar="NAME=FILE", help="repeat for each engine")
    e.add_argument("--audio-duration", type=float, help="seconds; default: from the run report beside a transcript")
    e.add_argument("--fillers", help="comma-separated hesitation words, instead of the built-in list")
    e.add_argument("--json", help="also write all details to this new file")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return {"transcribe": _transcribe, "engines": _engines, "import": _import, "evaluate": _evaluate}[args.command](args)
    except MediaAnalysisError as exc:
        print(f"error: {exc}", file=sys.stderr)
    except OSError as exc:
        print(f"error: OUTPUT_FAILED: {exc.strerror}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
