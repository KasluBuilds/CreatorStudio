# transcription_engines

Implementations behind `media_analysis.TranscriptionProvider`, an importer for transcripts made elsewhere, and a tool that
measures an engine. **No engine is chosen**: decision Q11 stays open and belongs to the user. Every transcript from here is
unverified until a person reviews it (`media_analysis.review`).

Python standard library plus a local ffmpeg. No model is bundled, and nothing is downloaded by this package.

## Use

From `orchestrator/`:

```
python -B -m transcription_engines transcribe talk.wav --model <folder>/ggml-small.bin --language hr --out <folder>
python -B -m transcription_engines engines jarvis.engine.json
python -B -m transcription_engines transcribe talk.wav --engine jarvis.engine.json --language hr --out <folder>
python -B -m transcription_engines import captions.srt --duration 312.4 --language hr --out <folder>
python -B -m transcription_engines evaluate --reference truth.srt --hypothesis base=<file> --hypothesis small=<file> --json result.json
```

`transcribe` and `import` write `<id>.transcript.json` plus `.srt` and `.vtt` for reading along; `transcribe` also writes
`<id>.run.json` (chunks, runtime, memory, places to check). Existing files are never replaced. Exit code 1 = error.

```python
FfmpegWhisperProvider(model_path, language="auto", *, max_chunk_s=28.0, isolate_quiet_s=3.0, use_gpu=False,
                      chunk_timeout_s=900.0, ffmpeg=None, runner=default_runner)     # .last_run after each transcribe
ExternalProvider(load_engine_file(path))             # an engine of another project: see ENGINE_PROTOCOL.md
discover(engines) -> [what each can do now]          choose(engines, language) -> (engine, reasons others were passed over)
transcribe_wav(provider, wav_path, media_id, *, language=None) -> Transcript         # outside a video project
import_transcript(path, media_id, duration_s=None, language=None, *, fmt=None) -> Transcript
export_transcript(transcript, path) -> Path                                          # .srt or .vtt
evaluate(reference, hypothesis, *, name, audio_s, runtime_s, peak_memory_bytes, fillers, min_silence_s) -> Evaluation
```

Inside a project, pass the provider to `media_analysis.pipeline.transcribe`. `runner(argv, timeout_s) -> RunResult` is
replaceable for tests. All errors are `EngineError` (a `MediaAnalysisError`) with a stable `.code`; an engine that cannot
run says why in `capabilities().reason`, for example `MODEL_MISSING` or `FILTER_MISSING`.

## The ffmpeg whisper provider

- **Model**: a whisper.cpp `ggml-*.bin` file. Its header, name and sha256 are read; name and sha256 are part of the provider
  version, so they are in the provenance and results of two models never share a file name. Path: plain ASCII only, because
  whisper.cpp in this ffmpeg could not open a folder with Croatian letters (`MODEL_PATH_UNSUPPORTED`).
- **Audio**: a PCM WAV, normally the 16 kHz mono analysis copy. It is only read.
- **Cutting**: the filter cuts at a fixed queue length, also inside a word. Here the cuts are planned from the measured level
  and each chunk is run alone: in the middle of the longest pause in the second half of the window, or at the quietest moment
  when there is no pause (reported as `CUT_WITHOUT_PAUSE`). Pauses of 3 s or more get their own chunk. The chunks cover the
  whole recording; quiet parts are recognised too, because a quiet aside is still speech.
- **Checked because the filter hides it**: an unknown language is only logged by the filter and it transcribes anyway, a failed
  recognition ends with exit code 0, and audio left in the queue can be lost. So the language is checked first, the log is
  searched for failures, and the amount of audio processed is compared with the chunk (`AUDIO_NOT_PROCESSED`).
- **Language**: with `auto` each chunk's detected language and probability are stored. With a fixed language nothing is
  stored per segment, because the engine then reports nothing. The provenance names a fixed language as `language` when it comes
  with the request (`transcribe_wav` does that; pass it to `pipeline.transcribe` too), otherwise only as `lang-...` in the version.
- **Marked, never removed**: a sound label such as `[Music]` (`SOUND_LABEL`), text where the level is quiet (`TEXT_IN_QUIET`), the same text three times in a row
  (`REPEATED_TEXT`), sound for which nothing was written, with its time range (`SOUND_WITHOUT_TEXT`: a chunk without any text,
  or 3 s or more of sound outside all texts), times beyond the audio (`TIME_CLAMPED`), text without duration (`ZERO_LENGTH`). See `last_run`.
- **No word times.** The filter has none, and none are derived.

## Import

SRT, WebVTT, whisper JSON, whisper.cpp JSON and bare lists or lines of segments (ffmpeg's filter); UTF-8 with or without BOM, anything else
is refused. The wording is kept exactly, including spaces, line breaks and Unicode form (decomposed letters are reported).
WebVTT markup is removed (speaker names go to the notes) and its character references are decoded when complete and known
(`&amp;`, `&#39;`); others are kept and noted. A malformed cue, a timing line inside a text (missing empty line), text after the
times on their line, an end before its start, a
time beyond `duration_s` (0.5 s tolerance) or a cue out of order refuses the whole file and lists every problem. Overlapping,
zero-length and empty cues and gaps in the SRT numbers are listed in `provenance.notes`. Without `duration_s` the times cannot be checked against the
recording. Word times are taken only where they fit the times and the text of their segment.

A bare list does not state its unit. Seconds or milliseconds is concluded from fractions, `duration_s` and the amount of text per
second, and noted; unless exactly one unit fits, the file is refused (`IMPORT_AMBIGUOUS_UNIT`). The command line writes nothing
when a text cannot be exported (an empty line, or a text that looks like a timing line).

## Evaluation

Word error rate = (substituted + dropped + added) / spoken words, without case and punctuation but with diacritics. The words
behind each count are listed, since a digit for a spoken number counts the same as a wrong word. Also: hesitation words and
immediate repetitions lost, diacritics lost, text in reference silence (gaps of 1 s or more), start and end drift where a
spoken and a written segment begin or end on the same word, runtime, real-time factor and peak memory (Windows only).

For a real measurement: transcribe the approved sample, let a person correct the exported SRT (wording **and** times), and use
that file as `--reference` for every engine. At most about 6300 x 6300 words.

## OBSERVED (2026-12-24)

Laptop with Ryzen 3 7320U, CPU only, ffmpeg 9.0.1 (gyan.dev full build). Other jobs were running at the same time, so runtimes are
**approximate**. Sample: 199.8 s of synthetic English speech (one Windows voice, 24 sentences read twice, 440 words, known
times, pauses of 0.3 to 12 s, one pause with faint noise). Models from `huggingface.co/ggerganov/whisper.cpp`, sha256 equal
to the published values.

`transcribe long.wav --model ggml-<m>.bin --language en`, then `evaluate --reference truth.srt ...`:

| | base (148 MB) | small (488 MB) |
|---|---|---|
| word error rate | 4.5 % | 4.5 % |
| substituted / dropped / added | 14 / 6 / 0 | 15 / 5 / 0 |
| fillers lost ("um", "uh") | 0 of 4 | 0 of 4 |
| repetitions lost ("I I") | **2 of 2** | **2 of 2** |
| text invented in 58 s of silence | 0 | 0 |
| start drift, median / max | -0.21 / 1.50 s | -0.34 / 1.50 s |
| end drift, median / max | 0.45 / 3.23 s | 0.37 / 1.29 s |
| real-time factor | about 0.24 | about 0.60 |
| peak memory | 300 MB | 696 MB |

All substitutions were number, unit and spelling forms ("sixty centimetres" -> "60 cm", "over night" -> "overnight"); the
dropped words belong to those and to the repetition. So Whisper **rewrites what was said** even on clean speech, which matters
for the project's rule to keep the creator's real words.

Why this way of cutting (base model, same sample):

| cutting | word error rate | words added | start drift max | real-time factor |
|---|---|---|---|---|
| filter default, `queue=3` | 10.9 % | 19 | 1.97 s | 0.64 |
| filter, `queue=30` | 5.9 % | 5 ("a bit of glue") | 8.16 s | 0.24 |
| filter, `queue=30` + Silero VAD model | 4.8 % | 0 | 11.89 s | 2.31 |
| pauses, up to 28 s | 4.5 % | 0 | 5.87 s | 0.26 |
| **pauses, up to 28 s, long pauses apart (default)** | 4.5 % | 0 | 1.50 s | 0.24 to 0.32 |
| pauses, up to 15 s, long pauses apart | 4.5 % | 0 | 7.72 s | 0.45 |

Every run costs one 30 s window however short the chunk is, so long chunks are cheaper. The VAD route needs a second model and
was about ten times slower, so it is not offered.

Sound without speech (20 s each, `transcribe_wav` with a fixed language; pink noise and tone only show what can happen):

| input | base | small |
|---|---|---|
| digital silence, `hr` | **invents a Croatian-like sentence**, marked `TEXT_IN_QUIET` | **invents a Croatian-like sentence**, marked `TEXT_IN_QUIET` |
| pink noise, `en` / `hr` | nothing (`EMPTY_OUTPUT`) / a bracketed label | bracketed labels |
| pulsing tone, `en` / `hr` | bracketed labels | bracketed labels |

English speech with the wrong hint `hr` (25 s): base wrote nearly the same English text, but small turned the first 12 s into
**invented Croatian-like sentences**, with no warning. A wrong language is not detected, so sentences that switch between
Croatian and English are a real risk. With `auto`, English was detected in every chunk of this sample.

Through `media_analysis.pipeline.transcribe` (temporary project, 25 s of the sample, base, `auto`): 6 segments saved, unverified,
model name and sha256 in the provenance. Repeating it a second later was refused by `save_transcript`, because its comparison
includes the creation time; reuse the saved transcript instead of transcribing again.

The base run was repeated after `SOUND_WITHOUT_TEXT` was added: again 36 segments, with two such warnings, both on the 12 s pause
with faint noise. They were false alarms: beside digital silence even faint noise counts as sound. Lines written by the real filter
(25 s sample) import with the unit concluded as milliseconds.

## Limits and NOT TESTED

- **Croatian, Kajkavian and mixed-language quality: UNKNOWN.** Only an English synthetic voice was available. Real voices, rooms,
  noise, music and several speakers are not tested either; the figures above say nothing about them.
- Recordings longer than 200 s, larger models, quantised models and other ffmpeg builds are not tested.
- `use_gpu`: one 30 s try was slower (11 s instead of 6 s); whether the GPU was used was not established.
- Segment times can be off by seconds; do not cut on them without checking the audio. Whisper often starts the first
  text of a chunk at the chunk start.
- A failure in one chunk fails the whole transcription; finished chunks are not kept.
- The filter's output of text containing quotation marks was not seen; both escaped and unescaped forms are read.
