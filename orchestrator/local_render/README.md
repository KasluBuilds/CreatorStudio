# local_render: ffmpeg renderer for validated edit plans (T-REN-001)

Turns an `edit_plan.EditPlan` into an MP4: a small review copy or a timeline-size file. It is the review/QC and offline
backend. DaVinci Resolve stays the decided editor. **Evidence: tests on synthetic media only. Nothing here is VERIFIED.**
Python standard library plus `ffmpeg`/`ffprobe` on PATH (or `CREATOR_FFMPEG`, `CREATOR_FFPROBE`).

```python
from local_render import render_plan, LoudnessTarget
r = render_plan(plan, out_path, profile="review", allowed_output_roots=[folder])   # or profile="final"
r.ok, r.path, r.frames, r.sha256, r.problems, r.to_dict()
```
Options: `overwrite=False`, `verify_sources=True`, `loudness=None`, `runner=None`
(`runner(argv, timeout_s, cwd) -> (return code, stdout, stderr)`, for tests). Bad input and failed renders never raise:
`ok` is False and `problems` has codes. Ctrl+C cleans up and is passed on.

| Module | Purpose |
|---|---|
| `layout.py` | plan -> intervals, source frames, sample positions (integers and Fractions only) |
| `graph.py` | ffmpeg arguments and filter graphs |
| `text.py` | titles and captions as an ASS file |
| `media.py` | process runner, probing, hashing, removing paths from error text |
| `output.py` | allowed targets, atomic publish |
| `render.py` | `render_plan`: the order of the steps, checks and cleanup |

## How it works
1. `validate_plan(plan, backend="local")`; any error stops here. Then the target and the sources are checked (sha256 against
   the plan, real frame rate, real frame count, streams). The size and time of each source are compared again at the end.
2. The picture is rendered in H.264 pieces (up to 6 inputs or 10 s of short intervals per process, a long interval alone).
   Each process must report exactly the planned number of frames. Pieces are joined without re-encoding, so there are no large
   intermediates. No B-frames are used, which keeps the join exact and costs some file size.
3. Each sound clip is extracted to raw 48 kHz stereo float and written at its exact sample; tracks are summed.
4. The joined file is written next to the target as `.<random>.partial.mp4`, probed (frame count, size, constant rate,
   codecs), hashed and renamed. Pieces and raw sound live in a private directory in the system temp folder. That is the only
   writing outside `allowed_output_roots`. Both are removed on success, failure, timeout and Ctrl+C.

## Conventions
* Timeline frame `t` shows source frame `first + floor((t - record_in) * source_rate / timeline_rate)`. The sound starts at the
  exact time of the first source frame, also when the file's streams start at different times.
* Picture: fit, zoom, pan, tilt as in `edit_plan/schema.py`; higher tracks on top; nothing there = black. Alpha is respected.
  Output is BT.709 limited range, H.264 yuv420p, AAC 48 kHz stereo, faststart. An untagged source is read as BT.709 from
  720 lines, else as BT.601.
* Dissolve frame k of N shows (k+1)/(N+1) of the new picture. A dip is fully black on the last frame before the cut.
  Transitions change the picture only: sound cuts at the cut, so handle speech is never heard.
* Sound: plain sum (no automatic levels), `audio_gain_db`, mono at full level on both sides, 5 ms fade inside a segment at a
  hard cut (not where the same recording simply continues), a limiter above -1 dBFS.
* Text: position and caption size from `edit_plan.capability`; titles 8 % of the shorter side; Arial bold with an outline;
  shrunk to at most half if a word or the lines would not fit, then warned. Braces and backslashes are shown literally.
* `review`: longest side at most 960, x264 veryfast crf 26. `final`: timeline size, medium crf 18.
* Loudness: off unless `loudness=LoudnessTarget(lufs)` is given. Then a first pass measures the mix, one constant gain is
  applied, and the finished file is measured again; `result.loudness` has all values. The default -14 LUFS is an implementer
  default: targets are OPEN in EDITING_ENGINE.md section 7.

## Problem codes
Warnings (the file exists): `SOURCE_DECODE_ERRORS` (a damaged original: ffmpeg fills the hole and still succeeds),
`SOURCES_NOT_CHECKED`, `SOURCE_HDR_NOT_TONEMAPPED`, `TEXT_MAY_NOT_FIT`, `AUDIO_ENDS_EARLY`, `LOUDNESS_NOT_APPLIED`, `LOUDNESS_TARGET_MISSED`, `CLEANUP_INCOMPLETE`.
Errors (no file): `PLAN_INVALID` with the plan's own codes, `INVALID_ARGUMENT`, `PLAN_TOO_LONG` (over 6 h), `ZOOM_TOO_LARGE`,
`OUTPUT_PATH_INVALID`, `OUTPUT_DIR_MISSING`, `OUTPUT_NOT_ALLOWED`, `OUTPUT_UNDER_PROJECTS`, `OUTPUT_BESIDE_SOURCE`,
`OUTPUT_IS_SOURCE`, `OUTPUT_EXISTS`, `SOURCE_MISSING`, `SOURCE_CHANGED`, `SOURCE_FORMAT_REFUSED`, `SOURCE_STREAM_MISSING`,
`SOURCE_RATE_MISMATCH`, `SOURCE_TOO_SHORT`, `PROBE_UNREADABLE`, `FFMPEG_MISSING`, `FFMPEG_NOT_STARTED`, `FFMPEG_FAILED`,
`RENDER_TIMEOUT`, `FRAME_COUNT_MISMATCH`, `SAMPLE_COUNT_MISMATCH`, `LOUDNESS_UNREADABLE`, `OUTPUT_CHECK_FAILED`,
`PUBLISH_FAILED`, `RENDER_INTERNAL_ERROR`. The end of ffmpeg's error text is in `detail`, with paths replaced.

## Limits
* Variable frame rate is refused. HDR is not tone-mapped (warned). Interlaced material is not deinterlaced and not reported.
* A zoomed picture is scaled whole: above 40 megapixels it is refused (about 4.4x on 1080p, 2.2x on 2160p, both 16:9).
* Whether text fits is estimated from mean letter widths. Text+ size in Resolve was not compared with this size.
* Only the first video and first audio stream of a source are used. Stereo output only.
* Temporary raw sound needs about 1.4 GB per hour and audio track in the system temp folder; free space is not checked first.
* The output directory must exist. Outputs under `CreatorStudio\Projects` are refused, as `edit_plan` does for exports.

## Observed (2026-12-24, Windows 11, ffmpeg 9.0.1, synthetic media)
* `cd orchestrator && python -B -I -m unittest discover -s tests -p test_local_render.py`: 18 tests OK in 61 s (57 to 83 s
  while other jobs used the CPU). Without ffmpeg on PATH: OK, 9 skipped, 3 s.
* The tests decode the results. Every frame of the synthetic sources shows its own number. Checked: all frame numbers for
  mixes of 25, 29.97 and 50 fps sources on 25, 29.97 and 60 fps timelines with both range conventions; 152 segments of 1 to 4
  frames; gaps, stills, transforms, dissolve and dip levels; tone frequency and level around cuts; text on its exact frames;
  MPEG-TS and late-starting video; a source with missing frames is refused.
* By hand: H.264 in MPEG-TS with open GOP, HEVC 59.94 fps, a rotated and an anamorphic file placed the right frames or shape;
  1080p25, 11 s with title and caption: review 3.5 s, final 9.6 s on a busy 8-thread machine. Croatian letters were
  looked at in decoded frames in 16:9 and 9:16.

NOT TESTED: real camera footage, HDR and interlaced sources, timelines over about a minute, more than two audio
tracks, a full disk, a real console Ctrl+C (tested as an exception raised in the runner), non-Windows systems.
