# editor: the Editor Agent's deterministic core (T-EDT-003)

**Evidence level: unit tests on synthetic transcripts only. Nothing here is VERIFIED.** Offline, Python 3.14 standard
library. It opens no media and runs no external program: it decides on text, frame numbers and measurements made elsewhere.

```python
from editor import EditorConfig, build_edit
result = build_edit(brief, inventory, transcript, audio=quiet, assets=assets, config=EditorConfig(captions=True), backend="local")
result.plan          # edit_plan.EditPlan, or None when the edit is refused
result.report        # edit_plan ValidationReport + EDITOR_* issues; check report.ok
result.decisions     # every kept/tightened pause, cut take, placed/skipped asset, label, caption estimate, with reason
result.suggestions   # things a person may want, never applied
result.asset_needs   # pictures that are missing
result.stats         # seconds: speech kept / removed / not chosen, silence tightened, total
```

## Inputs
* `brief`: a `creative_director` StoryBrief or its `to_dict()` form; it must pass `CreativeDirector.validate`. The
  recommended arc is used.
* `inventory`: the shape in `edit_plan/planner.py`.
* `transcript`: `{source_id: [{"start_frame", "end_frame", "text"}]}`, source frames, half-open. Optional per entry: `words`
  (`text` plus `start_frame`/`end_frame` or `start_s`/`end_s`; used only when they match the text word for word), `speaker`
  (`"creator"`; anything else refuses the edit) and `verification`.
* `audio`: `{source_id: [{"start_s", "end_s", "kind": "quiet"}]}` (`media_analysis.audio_analysis` gaps). A source without an
  entry was not measured; an empty list means measured and never quiet.
* `assets`: `asset_id`, `kind` (`b_roll`, `diagram`, `music`; `title_card`, `label`, `sfx` are recorded, not placed), `path`,
  `frame_rate`, `duration_frames`, `content_hash`, `rights` (`creator_owned`, `generated_local`, `attested`), `keywords`,
  optional `origin`, `has_video`, `has_audio`, `is_still`, `need_id`. An asset with a `need_id` goes where that need was.

## Rules
* **Cuts** fall only between transcript entries. The words, their order and the originals are never changed.
* **Pauses** over 1.0 s become 0.5 s when the transcript gap and measured quiet agree. Without audio data: only over 2.5 s,
  to 1.0 s. Never touched: pauses named in a section's `preserve`; pauses next to a moment of any kind except
  `central_statement`, `question`, `opinion`, `explanation` (so jokes, reveals, demonstrations, callbacks, `other` and unknown
  kinds are protected); pauses with sound the transcript does not explain. A preserve note that names no known pause or moment
  protects every pause of its section.
* **Repeated takes** are cut only if the first line breaks off (at least 3 words) and the next line says it again in full,
  or a line of at least 6 words is said twice in a row. Both cut points need a gap (measured quiet when there is audio data).
  Kept and only suggested: finished sentences that get extended, `!`, `?`, ellipses, short repeats, refrains, anything that
  touches a moment of the brief or a protected pause, different speakers, similar wording, restarts inside one entry.
* **Fillers** are reported, never removed.
* **Cold open**: when the recommended arc starts with one, or `force_cold_open` asks for the brief's grounded hook. Shown
  untouched, a joke with its setup and a joke or reveal with its reaction.
* **Pictures** (track `broll`, no sound) go over the words that match their keywords (exact, or a common Croatian case ending),
  2 to 6 s, at least 6 s apart, each asset once. Never over protected moments and the pauses around them, moments described as
  on-camera, or the cold open. Explanations and stretches of 30 s without a visual change become `AssetNeed`s; their ids depend
  only on the footage position, so they stay the same when the edit is rebuilt with the delivered assets.
* **Labels**: section titles of the brief, 3 s, upper third, at most 4. The Creative Director's automatic titles ("Part 2:
  humor or reaction", "Teaser") are working labels and are not shown; they stay as markers.
* **Music**: one cleared piece, local backend only, fixed -26 dB, once from the start, no loop or fade.
* **Captions**: exact slices of the transcript, one line of at most 42 characters, at most 4 s. Estimated times are recorded.
* The numbers are implementer defaults in `EditorConfig`, not creator decisions. `confidence` is a rule of thumb, not calibrated.

## Refusals and warnings
Refused (`plan=None`): `EDITOR_INPUT_INVALID`, `EDITOR_BACKEND_UNKNOWN`, `EDITOR_BRIEF_INVALID`, `EDITOR_BRIEF_UNUSABLE`,
`EDITOR_NO_ARC`, `EDITOR_NO_SOURCES`, `EDITOR_UNKNOWN_SOURCE`, `EDITOR_SOURCE_NOT_AV`, `EDITOR_INVENTORY_INVALID`,
`EDITOR_TRANSCRIPT_INVALID`, `EDITOR_TRANSCRIPT_MISMATCH` (the brief quotes other words), `EDITOR_AUDIO_INVALID`,
`EDITOR_ASSETS_INVALID`, `EDITOR_RANGE_OUTSIDE_SOURCE`, `EDITOR_NOTHING_TO_PLACE`, `EDITOR_SPEAKER_NOT_CREATOR`.
Warnings: `EDITOR_TRANSCRIPT_UNREVIEWED`, `EDITOR_NO_TRANSCRIPT`, `EDITOR_SPEAKER_NOT_STATED`,
`EDITOR_SPEECH_NOT_CHOSEN`.

## Limits
* The Creative Director lists every pause of 1.5 s or more in `preserve` ("keep unless audio shows it is dead air"). They are
  never cut here, so with its briefs only pauses between 1.0 and 1.5 s are tightened. Longer quiet ones become suggestions.
* Without audio data its briefs therefore get no pause tightening at all.
* Speech the brief's arc leaves out stays out. The Creative Director only covers its moments and up to 60 s between them, so
  material without moments is lost there; `EDITOR_SPEECH_NOT_CHOSEN` and `stats` say how much.
* Nobody looks at the picture: silent action in a pause is only protected when the brief marks a moment there.
* Quality depends on transcript segmentation: a restart inside one entry is reported, not cut.
* Dialogue sources need picture and sound. Only plain cuts; no transforms, dissolves, ducking or loudness measurement.

## Observed
`cd orchestrator && python -B -I -m unittest discover -s tests -p test_editor.py`: 44 tests passed in about 12 s on Windows 11,
Python 3.14. They build briefs with the real `CreativeDirector` and validate every plan again with
`edit_plan.validate_plan`; one test checks cut and picture placement rules on 60 random transcripts. Separately, 2,500
random single-value corruptions of the inputs raised no exception (one-off script, not in the repository).

NOT TESTED: real footage, real speech-engine output, rendering or Resolve assembly of these plans, whether the result is a
good edit for a viewer.
