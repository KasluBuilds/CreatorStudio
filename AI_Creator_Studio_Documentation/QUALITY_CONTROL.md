# Quality Control and Autonomous Review

**Status:** the deterministic checks, the report and the bounded revision loop are **implemented and unit-tested on synthetic media** in `orchestrator/quality_control/` (T-QC-001, see its README). They are **not VERIFIED**: no Resolve render and no real footage has been checked. Sections 2 to 6 describe the target; "Coverage" under each list says what exists. All thresholds are implementer defaults (question 14 in `DECISIONS_AND_OPEN_QUESTIONS.md` is OPEN).

## 1. Purpose

Prevent technical failures and identify editorial problems before final delivery. QC should be evidence-based and specific, not a vague “make it better” loop.

## 2. Technical checks

### Media/timeline
- All referenced source files exist and are online.
- No accidental offline media.
- Timeline duration and frame rate are correct.
- Segment in/out points are within source bounds.
- Audio/video sync is maintained.
- No unintended gaps, overlaps or black frames.
- Track routing and channel mapping are correct.

### Render
- Output file exists and is non-zero.
- Container, codec, resolution, frame rate and duration match target.
- Audio and video streams are present.
- File decodes and plays.
- No render job remains failed or indefinitely pending.
- Export path is inside an allowed output directory.

### Platform framing
- Correct aspect ratio and dimensions.
- Important subjects/text remain in safe areas.
- No essential content cropped.
- Captions are readable on a phone.
- Audio is intelligible.

### Coverage
- **Implemented:** planned content (samples of each shot, presence of planned text, and the sound level over time are compared with the planned range of the original; planned gaps are black and silent); file present; container, codecs, pixel format; frame size (review copies may be scaled, the shape must match); exact frame rate and decoded frame count; full decode; streams; length and start of sound against picture; black, frozen and silent parts; clipping, true peak, loudness, silent channel; accidental gaps; plan validation (source bounds, overlaps); caption time, reading speed, lines, overlap and sync with the quoted words; originals present and unchanged (sha256).
- **Around it (`upload_checks`):** recordings are played through before a project is made (with `--quick` only their headers are read, and the report says so), and every finished file is compared with the limits of its platforms (`platform_checks.json`). A misfit is a warning for a person, not a failed check.
- **Estimated, not measured:** text inside the frame and its safe area.
- **Not covered:** every single frame and word of the content (a short wrong insert, another moment of an unchanging shot, or speech with the same rhythm is not noticed); the wording of text on screen; render-job state and the export directory (the renderers and `edit_plan` handle these), channel routing beyond a silent channel, lip sync, cropping of subjects, intelligibility.
- A detection is judged against the plan and the original. A planned gap, still or dip, and a pause or black part that is in the recording itself, is listed as explained and is not an issue.

## 3. Editorial checks

- Opening makes a truthful promise.
- Story is coherent and understandable.
- No context-critical sentence has been removed.
- Jokes and reactions retain timing.
- Meaningful pauses are preserved.
- B-roll supports the point being made.
- Graphics do not contradict narration.
- Music/effects do not mask speech.
- Short-form clips have independent context and payoff.
- Creator’s actual speech and personality remain intact.

### Coverage
- **Implemented:** sentences whose start, end or inner part was cut away (needs a transcript; a removed pause is not reported); very short shots; captions quote the transcript; rights stated for every source that is not the creator's own; average level of music against speech.
- **Not automatically decidable:** everything else in this list. Each report names these points for a person; they are never counted as passed.

## 4. Review artifacts

Use:
- Low-resolution review render.
- Representative frame samples.
- Audio samples/waveform.
- Transcript with source/timeline timecodes.
- Timeline metadata and edit plan.
- Asset manifest and rights status.

**Implemented:** still frames of every shot and every issue (`extract_frames`), and the report as JSON and Markdown. The review render comes from the renderer. Audio samples and waveforms: PROPOSED.

## 5. Issue format

Each issue should contain:
- `issue_id`
- severity: blocker / major / minor / subjective
- timestamp or frame range
- category
- observed evidence
- expected result
- proposed correction
- confidence
- whether automatic correction is safe

**Implemented** with these fields plus a stable `code`, the check, and the segment and caption ids. Severity comes from one table (`rules.py`): blocker = must not be delivered; major = a viewer notices it; minor = below a comfortable default; subjective = taste (no automatic check produces it). A blocker or major issue fails the report. A required check that did not run makes it `incomplete`, never a pass.

## 6. Retry and stop policy

- Fix blockers before export.
- Recheck after each targeted correction.
- Limit automatic revision cycles.
- If repeated fixes fail or the issue is subjective/ambiguous, report it instead of looping indefinitely.
- Never sacrifice meaning or creator authenticity to satisfy a simplistic metric.

**Implemented** as `revision_loop`: render, check, apply one set of safe corrections, render again. It stops on a pass, when no safe correction is left, when a round brings no improvement, or after `max_rounds` renders (default 3, implementer default), and returns every round and the unresolved issues. Safe corrections are limited to caption length, small caption overlaps, gaps of a few frames, and lower gain (local renderer only). A correction that would change, drop or reorder dialogue or caption words is refused.

## 7. Current validation baseline

The project has verified one minimal MP4/H.264 export through Resolve Free 21.0.4.5. The QC package has only checked small files made with ffmpeg: its tests inject defects (black, frozen, silent, clipped, truncated, wrong size, rate and length, missing audio) and find each one, and a clean render has no issue. NOT TESTED: Resolve renders, real footage, long files, vertical exports from a renderer. Judging a video editorially remains a person's task.
