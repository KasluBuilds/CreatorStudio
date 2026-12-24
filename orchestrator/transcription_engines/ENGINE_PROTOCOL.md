# Connecting a speech engine from another project

For whoever builds the engine, in particular the J.A.R.V.I.S. project, which will supply Croatian speech recognition.
Status: the CreatorStudio side is IMPLEMENTED and tested with a deterministic stand-in program. **No J.A.R.V.I.S. engine has
been connected**; none existed when this was written (2026-12-24). Croatian recognition is an outside dependency of
CreatorStudio and is not developed here. Until then `FfmpegWhisperProvider` or an imported SRT/VTT/JSON file is used.

## The idea

The engine is a program. CreatorStudio starts it, gives it a WAV file, and reads one JSON object from its standard output.
Nothing is imported in either direction, so the engine may use any language, Python version, packages and models.

## Engine file

A JSON file on the user's computer. It is not committed (it holds local paths).

```json
{"protocol": "creatorstudio-transcription/1",
 "name": "jarvis",
 "command": ["C:/path/to/jarvis/.venv/Scripts/python.exe", "-m", "jarvis_speech"],
 "options": {"model": "large", "beam": 5},
 "timeout_s": 3600,
 "capabilities_timeout_s": 60}
```

`options` go to the engine unchanged and into the provenance of every transcript, so they must not hold credentials, logins or
local paths. Names such as `token`, `auth` or `user`, absolute paths and addresses with a login are refused. Name a model
(`"model": "large"`), do not give its path; paths belong in `command` or in the engine's own configuration.

## Call 1: `<command> capabilities`

```json
{"protocol": "creatorstudio-transcription/1", "version": "2.1.0+hr-large-v1", "available": true,
 "languages": ["hr", "en"], "varieties": ["kajkavian"], "word_timestamps": true, "speaker_labels": false}
```

- `version` must change whenever the same audio could give other words: engine, model and decoding settings. It decides
  whether an existing transcript is used again. It is stored, so no local path in it.
- When it cannot run: `"available": false` and a `reason` a person can act on; nothing else is needed then. Answer quickly and do not load the model.
- `languages`: tags as `hr`, `en`, `hr-HR`; `"*"` for any. List a variety only if it is really supported.
- `"synthetic": true` is required from a stand-in; its transcripts are marked as not real. Unknown fields are refused, so a
  misspelled one cannot pass for a real engine.

## Call 2: `<command> transcribe --request <file>`

The request file (UTF-8):

```json
{"protocol": "creatorstudio-transcription/1", "audio_path": "C:/.../audio.wav", "media_id": "m1", "duration_s": 312.4,
 "language": "hr", "want": {"word_timestamps": true, "speaker_labels": false}, "options": {"model": "large", "beam": 5}}
```

The audio is a PCM WAV, normally 16 kHz mono. Read it only; write nothing next to it. `language` is null when the engine
should detect it. The answer:

```json
{"protocol": "creatorstudio-transcription/1", "version": "2.1.0+hr-large-v1",
 "segments": [{"start_s": 0.42, "end_s": 2.9, "text": "Danas testiram ventilator.", "language": "hr", "confidence": 0.93,
   "words": [{"text": "Danas", "start_s": 0.42, "end_s": 0.8, "confidence": 0.98},
             {"text": "testiram", "start_s": 0.85, "end_s": 1.6}, {"text": "ventilator.", "start_s": 1.7, "end_s": 2.9}]}],
 "warnings": [{"start_s": 14.0, "code": "NOISE", "message": "loud background noise"}]}
```

| Field of a segment | Rule |
|---|---|
| `start_s`, `end_s`, `text` | required; seconds from the start of the audio, 0 <= start < end; segments in time order |
| `words` | only if `word_timestamps` was announced; joined with single spaces they must be the text, in order, inside the segment |
| `language`, `variety`, `language_confidence`, `language_spans` | what the engine itself found. `language_spans`: `{"start_char", "end_char", "language"}` for mixed speech |
| `confidence` | the engine's own value from 0 to 1. Leave it out rather than invent one |
| `speaker_id` | only if `speaker_labels` was announced; a stable label such as `S1`, never a guessed name |

Times past the end of the audio by up to 0.25 s are cut to the end; anything later is refused. Unknown fields are refused
everywhere, so a misspelled one is noticed. A segment that covers the time of the one before it is reported as `REPEATED_SEGMENT`. **Write what was said**: no corrected grammar, no removed fillers or repeats, no translation.
The editor cuts by these words and captions quote them.

Best for editing: word times, segments of one sentence or phrase, and pauses left between segments, not swallowed by them.

## Errors

Print this and end with any exit code. Everything else for people (progress, logs) goes to standard error, which is not stored.

```json
{"protocol": "creatorstudio-transcription/1", "error": {"code": "OUT_OF_MEMORY", "message": "the model needs 6 GB"}}
```

`code` is capital letters, digits and `_`. CreatorStudio adds: `ENGINE_FILE_MISSING`, `ENGINE_FILE_INVALID`,
`ENGINE_NOT_STARTED`, `ENGINE_TIMEOUT` (the program and what it started are stopped; a helper that detached itself is the engine's own to stop), `ENGINE_FAILED`, `ENGINE_ANSWER_INVALID`,
`ENGINE_PROTOCOL_MISMATCH`, `ENGINE_VERSION_CHANGED`, `ENGINE_UNAVAILABLE`, `EMPTY_OUTPUT`.

## Trying an engine

From `orchestrator/`:

```
python -B -m transcription_engines engines jarvis.engine.json
python -B -m transcription_engines transcribe talk.wav --engine jarvis.engine.json --language hr --out <folder>
python -B -m transcription_engines evaluate --reference checked.srt --hypothesis jarvis=<file> --hypothesis whisper=<file>
```

`evaluate` needs a transcript a person has checked. Do this on real recordings before the engine is used for a video: the
stand-in proves the connection, not the quality.

## In CreatorStudio

`ExternalProvider(load_engine_file(path))` is an ordinary `media_analysis.TranscriptionProvider`. `discover(engines)` lists
what each engine can do now; `choose(engines, language)` takes the first usable one in the user's order and returns the
reasons why earlier ones were passed over. The caller has to show those: a fallback is never silent.
