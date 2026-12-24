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
result.stats         # seconds: speech chosen / kept / removed / left out, silence tightened, time removed, total
```

## Inputs
* `brief`: a `creative_director` StoryBrief or its `to_dict()` form; it must pass `CreativeDirector.validate`. The
  recommended arc is used.
* `config.coverage`: `"brief"` (default) places the arc's ranges. `"full"` keeps every transcript entry known to be the
  creator's, in recording order, sources in inventory order; the brief then only supplies protected moments, notes, section
  titles and markers. Use it when nobody has judged the material. In both modes an entry counts as the creator's when its `speaker` is
  `"creator"` (and no moment says `other`), or when it has no `speaker` and lies in a moment attributed to the creator.
  Unlabelled entries outside such moments are left out with a record; a line labelled as someone
  else's is left out with full coverage and refuses the edit when the brief's ranges include it. Full coverage uses equal
  files (same hash or path) once and warns about recordings without a transcript or missing from the inventory. No cold open. Speech before the first section gets a "Lead-in" marker.
* `inventory`: the shape in `edit_plan/planner.py`.
* `transcript`: `{source_id: [{"start_frame", "end_frame", "text"}]}`, source frames, half-open. Optional per entry: `words`
  (`text` plus `start_frame`/`end_frame` or `start_s`/`end_s`; used only when they match the text word for word), `speaker`
  (`"creator"`, another label, or null) and `verification`.
* `audio`: `{source_id: [{"start_s", "end_s", "kind": "quiet"}]}` (`media_analysis.audio_analysis` gaps). A source without an
  entry was not measured; an empty list means measured and never quiet.
* `assets`: `asset_id`, `kind` (`b_roll`, `diagram`, `music`; `title_card`, `label`, `sfx` are recorded, not placed), `path`,
  `frame_rate`, `duration_frames`, `content_hash`, `rights` (`creator_owned`, `generated_local`, `attested`), `keywords`,
  optional `origin`, `has_video`, `has_audio`, `is_still`, `need_id`. An asset with a `need_id` goes where that need was.

## Rules
* **Cuts** fall only between transcript entries. The words, their order and the originals are never changed.
* **Pauses** over 1.0 s become 0.5 s when the transcript gap and measured quiet agree. Without audio data: only over 2.5 s,
  to 1.0 s. A pause the brief lists with its generic note ("keep unless audio shows it is dead air") becomes 0.8 s
  (`named_pause_kept_s`), and only when the audio was measured and is quiet. Never touched: pauses with any other note; pauses next to a moment of any kind except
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
* **Captions**: exact slices of the transcript, one line of at most 42 characters, 1 s (aimed at) to 4 s. A line that is one word
  too long becomes two balanced captions. A line spoken in under 1 s is split together with a neighbour that follows at once;
  a short caption stays into the pause after it, also over a cut, or the next one of the same section starts up to 0.25 s later. At about 5 words per second a caption can
  still be under 0.4 s. Estimated times are recorded.
* The numbers are implementer defaults in `EditorConfig`, not creator decisions. `confidence` is a rule of thumb, not calibrated.

## Refusals and warnings
Refused (`plan=None`): `EDITOR_INPUT_INVALID`, `EDITOR_BACKEND_UNKNOWN`, `EDITOR_BRIEF_INVALID`, `EDITOR_BRIEF_UNUSABLE`,
`EDITOR_NO_ARC`, `EDITOR_NO_SOURCES`, `EDITOR_UNKNOWN_SOURCE`, `EDITOR_SOURCE_NOT_AV`, `EDITOR_INVENTORY_INVALID`,
`EDITOR_TRANSCRIPT_INVALID`, `EDITOR_TRANSCRIPT_MISMATCH` (the brief quotes other words, or its ranges and
moments do not start and end with transcript entries), `EDITOR_AUDIO_INVALID`,
`EDITOR_ASSETS_INVALID`, `EDITOR_RANGE_OUTSIDE_SOURCE`, `EDITOR_NOTHING_TO_PLACE`, `EDITOR_SPEAKER_NOT_CREATOR`.
Warnings: `EDITOR_TRANSCRIPT_UNREVIEWED`, `EDITOR_NO_TRANSCRIPT`, `EDITOR_SPEECH_NOT_ATTRIBUTED`,
`EDITOR_SPEECH_NOT_CHOSEN`; `EDITOR_OTHER_VOICE_AUDIBLE` (a left-out line overlaps a kept one);
with full coverage `EDITOR_SOURCE_LEFT_OUT`.

## Limits
* The Creative Director lists the pauses of 1.5 s or more around its moments in `preserve`, so without audio data those are
  never tightened. A restart whose own pause is listed there is suggested, not cut.
* With `coverage="brief"`, speech the arc leaves out stays out. The Creative Director only covers its moments and up to 60 s between them, so
  material without moments is lost there; `EDITOR_SPEECH_NOT_CHOSEN` and `stats` say how much.
* Nobody looks at the picture: silent action in a pause is only protected when the brief marks a moment there.
* Quality depends on transcript segmentation: a restart inside one entry is reported, not cut.
* Dialogue sources need picture and sound. Only plain cuts; no transforms, dissolves, ducking or loudness measurement.

## Observed
`cd orchestrator && python -B -I -m unittest discover -s tests -p test_editor.py`: 63 tests passed in about 25 s on Windows 11,
Python 3.14. They build briefs with the real `CreativeDirector` and validate every plan again with
`edit_plan.validate_plan`; one test checks cut and picture placement rules on 60 random transcripts. Separately, 2,500
random single-value corruptions of the inputs raised no exception (one-off script, not in the repository).

NOT TESTED: real footage, real speech-engine output, rendering or Resolve assembly of these plans, whether the result is a
good edit for a viewer.
