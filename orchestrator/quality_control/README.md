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
heard at each frame · `render_checks.py`, `plan_checks.py` the checks · `qc.py` the check list and verdict · `correctors.py` ·
`loop.py` · `report.py` · `samples.py`.

## Conventions
* Verdict: any blocker or major issue = `fail`; otherwise a required check that did not run = `incomplete`; otherwise `pass`.
* Every check gives one record: `passed`, `failed`, `not_run` (with the reason) or `not_applicable`. `not_run` is never a pass.
  Not required: `dialogue_sentences`, `music_against_speech`, and `originals_unchanged` when `verify_sources=False` in the
  review profile (the final profile always requires it).
* Frame ranges are half-open timeline frames from 0. `timecode` is the position in the file.
* Black, frozen or silent parts are compared with the plan first (gap, still, dip to black, no sound planned), then with the same
  range of the original. What the original shows too is listed under `measured.explained`, not reported.
* The plan's `qc_expectations` are listed with the check that decided each; `custom` ones are `needs_person`.
* `human_review` lists what QUALITY_CONTROL.md asks for and no check here can decide.

## Corrections
`extend_caption`, `trim_caption_overlap`, `close_short_gap`, `lower_gain` (local backend only). `propose` refuses any result that
changes, drops or reorders dialogue or caption words, or adds a validation error for the backend. `auto_correction_safe` is true
only when a concrete permitted change exists. The loop applies one set per round (no item twice), starts each set from the best
plan so far, drops a set that did not improve the report, and never applies the same change twice.

## OBSERVED
* `cd orchestrator && python -B -I -m unittest discover -s tests -p test_quality_control.py` (Windows 11, Python 3.14, ffmpeg
  9.0.1): 43 tests OK in about 40 s. 13 of them use real files made with ffmpeg and find: a black section and a single black frame, a
  frozen picture, lost speech, wrong shape, size, rate and length, a missing audio stream, a truncated and an unreadable file,
  clipping, music above speech, a cut-off sentence. A clean render has no issue in either profile.
* One manual run on files from the `local_render` working copy of 2026-12-24 (320x180, 7 s; dissolve, still, title, caption, music
  with gain, planned gap): both profiles `pass`, and the loop corrected an unreadable caption.

## NOT TESTED
Files rendered by DaVinci Resolve, real footage, long files, HEVC, 10-bit, stereo with a dead channel in a real file, variable
frame rate files, NTSC rates in a real file.

## Limits
* Thresholds are not calibrated; confidence values are judgements of the method, not probabilities.
* Speech lost under music is not silence and is not found. Speech intelligibility and lip sync are not measured.
* Start and end of a frozen range are a few frames off, because encoders keep refining a stopped picture. Detector times have six
  significant digits, so positions get coarse beyond about 2.7 hours.
* Clipping means decoded samples near full scale (-0.5 dBFS). A mix clipped and then turned down is not found.
* Text boxes and line counts are estimated from placement defaults and average letter widths, not read from the picture.
* Caption sync is as fine as the quoted transcript range. Sentence checks need a transcript whose entries are sentences or phrases.
* If an original cannot be read, a black, frozen or silent part is reported with lower confidence instead of being explained.
* Only the first audio stream is measured.
