# quality_control — checks of a rendered file against its edit plan, and the revision loop (T-QC-001, M-LFE-02)

**Evidence level: implemented and unit-tested on synthetic media. Nothing here is VERIFIED.** Python standard library plus the
local `ffmpeg`/`ffprobe`. Files are only read; the one function that writes is `extract_frames` (PNG files into a given folder).

## Use
```python
from quality_control import run_qc, revision_loop, render_markdown, extract_frames

report = run_qc(plan, "out.mp4", profile="review", transcript=transcript)     # or profile="final"
report.verdict            # "pass" | "fail" | "incomplete"
report.to_dict(); render_markdown(report)
extract_frames(plan, "out.mp4", "frames", report=report)                      # stills of every shot and issue

result = revision_loop(plan, render, qc=functools.partial(run_qc, transcript=transcript), max_rounds=3)
result.stopped_because    # "passed" | "no_safe_correction" | "no_improvement" | "max_rounds" | "checks_incomplete"
```
* `run_qc(plan, render_path, *, profile, transcript, thresholds, verify_sources=True, runner=None, backend="local", timeout_s=1800)`.
  `render_path=None` (failed render) still checks the plan. `backend` is the one the plan was made for ("local" or "resolve").
* `render(plan, round_no)` returns the path of the file it rendered and raises on failure. Give each round its own path.
  With `functools.partial(run_qc, ...)` and Resolve, pass `backend="resolve"` to both the partial and `revision_loop`.
* `max_rounds` counts renders, the first included. The returned plan is always one that was rendered and checked.

## Modules
`rules.py` every issue code with severity, expectation and correction (the one severity table) · `thresholds.py` every limit as
data, each an implementer default (Q14 is OPEN) · `media.py` ffprobe/ffmpeg measurement · `plan_map.py` what should be seen and
heard at each frame · `content_checks.py` is it the planned content · `render_checks.py`, `plan_checks.py` the checks · `qc.py` the check list and verdict · `correctors.py` ·
`loop.py` · `report.py` · `samples.py`.

## Conventions
* Verdict: any blocker or major issue = `fail`; otherwise a required check that did not run = `incomplete`; otherwise `pass`.
* Every check gives one record: `passed`, `failed`, `not_run` (with the reason) or `not_applicable`. `not_run` is never a pass.
  Not required: `dialogue_sentences`, `music_against_speech`, and `originals_unchanged` when `verify_sources=False` in the
  review profile (the final profile always requires it).
* Frame ranges are half-open timeline frames from 0. `timecode` is the position in the file.
* A frozen part counts only when the original clearly moves there (compared at 64x36, so sensor noise does not count). A silent part
  is a recorded pause only when the original has no sound of 0.1 s or more anywhere in it.
* `render_is_current` is read back: the file's sha256 is compared with the report's.
* Black, frozen or silent parts are compared with the plan first (gap, still, dip to black, no sound planned), then with the same
  range of the original. What the original shows too is listed under `measured.explained`, not reported.
* Content (`picture_content`, `sound_content`, both required): 3 to 5 frames of every shot of at least 0.5 s, reduced to 32 cells
  on the longer side, are compared with the same moment of the original (+-1 frame) after the planned fit, zoom and pan; rows with
  planned text are left out. Much more fine detail than the original
  has is a difference too. Planned text must change the picture at its place: the middle frame of each text is compared pixel by
  pixel (shorter side 480), because white letters with a black outline average to grey. The middle frame of a planned gap is read
  the same way. The level over time in three bands (20 ms steps,
  parts of up to 10 s) is compared with the sum of the planned sounds. Planned gaps must be black and silent. Only clear
  disagreement is an issue. An original that cannot be read makes the check `not_run`, so the verdict is `incomplete`. Parts that
  are too short or unclear are named in `human_review`.
* The plan's `qc_expectations` are listed with the check that decided each; `custom` ones are `needs_person`.
* `human_review` lists what QUALITY_CONTROL.md asks for and no check here can decide.

## Corrections
`extend_caption`, `trim_caption_overlap`, `close_short_gap`, `lower_gain` (local backend only). `propose` refuses any result that
changes, drops or reorders dialogue or caption words, or adds a validation error for the backend. `auto_correction_safe` is true
only when a concrete permitted change exists. The loop applies one set per round (no item twice), starts each set from the best
plan so far, drops a set that did not improve the report, and never applies the same change twice.

## OBSERVED
* `cd orchestrator && python -B -I -m unittest discover -s tests -p test_quality_control.py` (Windows 11, Python 3.14, ffmpeg
  9.0.1): 55 tests OK. The time depends on the machine's load (138 s and 196 s with other work running). 19 of them use real files made
  with ffmpeg and find: another recording, wrong ranges, swapped segments, missing b-roll and caption, a filled gap, a nearly
  black section, sound replaced by noise, sound of another range, sound 0.2 s late, black, frozen and silent parts, words lost
  inside a recorded pause, wrong shape, size, rate and length, missing audio, truncated and unreadable files, clipping. Without a
  blocker or major issue: a clean render, a rough copy (noise, grade, fades, strong compression), a noisy locked-off shot.
* Manual runs on files from the `local_render` working copy of 2026-12-24: 320x180 with dissolve, still, title, caption, music and a
  gap: `pass` in both profiles. Noisy 29.97 fps original with 44.1 kHz sound on wide and tall timelines at 29.97 and 25 fps, with
  and without a 3.16x zoom: no picture issue, but `SOUND_SHIFTED` by 0.22 s in the second segment. That was a real error in the
  file (the renderer read the original at the wrong place), not a false alarm; with 48 kHz sound there is no shift.

## NOT TESTED
Files rendered by DaVinci Resolve, real footage, long files, HEVC, 10-bit, stereo with a dead channel in a real file, variable
frame rate files, NTSC rates in a real file.

## Limits
* **What a pass does not prove about content.** Between the compared frames a short wrong insert is not seen. Another moment of a
  shot that hardly changes looks the same; only its sound can show the mistake. Sound is compared by level, not by words: speech
  under music, or other speech with the same rhythm, is not noticed, and a steady tone or noise only by its rough colour. Whether
  the text on screen is the planned text is not read. These points are in `human_review` of every report.
* Also not noticed: words replaced by another sound for about 1 s inside a long shot, and a cut that is 2 frames off.
* The checks expect the picture and sound of the original without effects, as `local_render` makes them. After effects added by hand
  (for example in Resolve) a faithful file can fail: denoised or gated speech whose pauses become truly silent gives
  `SILENCE_IN_DIALOGUE`, and a vignette with sharpening gives `PICTURE_NOT_AS_PLANNED` (correlation about 0.8). A person has to
  judge those.
* A tiny movement that stops in the render is not reported as frozen (it cannot be told from a review copy's loss of detail).
* Content comparison starts one ffmpeg process per compared frame and per 10 s of planned sound; a 3-minute 1080p video with 60 captions took 95 s (OBSERVED once,
  synthetic noise); a 10-minute one was not measured with this version.
* Thresholds are not calibrated; confidence values are judgements of the method, not probabilities.
* Speech lost under music is not silence and is not found. Speech intelligibility and lip sync are not measured.
* Start and end of a frozen range are a few frames off, because encoders keep refining a stopped picture. Detector times have six
  significant digits, so positions get coarse beyond about 2.7 hours.
* Clipping means decoded samples near full scale (-0.5 dBFS). A mix clipped and then turned down is not found.
* Text boxes and line counts are estimated from placement defaults and average letter widths, not read from the picture.
* Caption sync is as fine as the quoted transcript range. Sentence checks need a transcript whose entries are sentences or phrases.
* If an original cannot be read, a black, frozen or silent part is reported with lower confidence instead of being explained.
* Only the first audio stream is measured.
