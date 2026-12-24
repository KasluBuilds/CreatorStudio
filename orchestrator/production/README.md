# production

The stage runner: one command takes a project from footage to a checked long-form file and vertical shorts. How to use it, what it asks and what each stage does: `AI_Creator_Studio_Documentation/PRODUCTION_PIPELINE.md`.

Status: implemented and tested on synthetic media. NOT TESTED on real footage or a live Resolve; nothing here is VERIFIED.

| File | Job |
|---|---|
| `runner.py` | order, lock, resuming, turning every outcome into recorded state |
| `changes.py` | reopens stages whose settings changed, moves outdated deliverables to `superseded/` |
| `stages.py` | one handler per stage; calls the packages and returns the files it wrote |
| `material.py` | the project's data in the form the planner and the editor need |
| `config.py` | `production.json`, strictly checked |
| `context.py` | what a handler gets: project, settings, services, journaled steps |
| `report.py`, `cli.py` | `REPORT.md`, command line |

Rules the code keeps:

- A handler returns the files it wrote; `creator_state` checks that they exist before the stage counts as completed.
- `NeedsInput` stops with a question, `StageFailed` with a reason. Any other error is logged with its traceback and fails the stage.
- An open destructive step is never repeated. Repeatable steps are evaluated again after a crash.
- `Services` replaces the speech engine, network transport, asset providers and Resolve adapter in tests.

## Observed

- `tests/test_production.py`: runner, settings and command line with stand-in stages.
- `tests/test_production_e2e.py` (needs ffmpeg, about two minutes): generated footage with an imported Croatian transcript, through three questions, to a long-form file with every sentence present once, dead air removed, and a 1080x1920 short; a second run repeats nothing; a damaged output is noticed; the original is unchanged. The Resolve path runs against `FakeResolve`, whose render job is replaced by a local render.
- By hand on 2026-12-24: 67 s of footage with a synthetic English voice, recognised by whisper `base` through `FfmpegWhisperProvider`, delivered a long-form file with captions. No short: both ideas were refused for lacking a hook or a payoff.

## Known limits

- `creative_director` can refuse its own brief when a cold open is also a callback's payoff. The stage then plans again without a cold open and says so.
- An asset the editor asked for and nobody supplied stays a listed gap.
