# Mission record: production pipeline, 2026-12-24

Durable record of the overnight mission (Main, deadline 11:30 Europe/Zagreb). It lets another session continue without the
conversation. Status of record stays in `PROJECT_STATUS.json` and `ACTIVE_TASKS.json`; where they disagree with this file, they win.

## Objective

Turn the separate offline libraries into one production chain: footage in, story brief, reasoned edit plan, assembled timeline,
checked render, long-form file and vertical shorts out. Before this night `edit_plan` was unmerged (pull request #113). `resolve_executor` could run typed requests, but nothing built a plan, a timeline or a checked file from the creative brief.

## Start state (OBSERVED 02:43)

- `main` at `a110da8933e8`, clean; CI was green on the head of #261, the last merged pull request (CI does not run on `main` itself). Milestones: implementation 43.0 %, verification 16.5 % (weights PROPOSED).
- No Supervisor, worker gateway or Resolve process was running. About 5 GB of memory free.
- Open pull requests: #113 (edit plan, approved in November, never merged), #34 (Creator DNA, another stream), #31 (documentation).
- Resolve needs its in-app bridge, which only Lukas can start. No live Resolve step was possible.

## Workstreams

| Task | Package | Milestone |
|---|---|---|
| T-EDT-001 (PR #113) | `edit_plan` 0.2 | M-EDT-01 |
| T-EDT-003 | `editor`: pacing, repeats, captions, B-roll | M-EDT-01 (planning workflow) |
| T-ASM-001 | `timeline_assembly`: plan to Resolve timeline, offline | M-EDT-02 |
| T-REN-001 | `local_render`: ffmpeg review and offline render | M-LFE-02 |
| T-QC-001 | `quality_control`: checks and revision loop | M-LFE-02 |
| T-SFE-001 | `short_form`: vertical cutdowns | M-SFE-01 |
| T-TRN-001 | `transcription_engines`: local engine behind the provider interface | M-MED-02 |
| T-RSR-002 | `research_providers`: live sources | M-RSR-02 |
| T-AST-005 | `asset_sources`: Commons, local graphics, needs resolver | M-AST-02 |
| T-PRD-001 | `production`: the stage runner and the end-to-end test | M-LFE-01, M-LFE-03, M-HRD-01 |
| T-PRD-002 | records only: ownership entries, status, roadmap, this file | none |

Each lane is one Claude Code subagent with its own worktree and branch. Main merges through `dev_supervisor.integrate` after an
independent review by an agent that did not write the change.

## Decisions

1. **Tasks instead of a wave.** `dev_supervisor.testreq` refuses every wave pull request because lane test evidence is not supported.
2. **Subagents instead of Supervisor workers.** The dispatch gate allows one worker at a time on a free route that was failing with
   429/503 in November, and its gateway was not running. The Supervisor's claim, evidence, preflight and merge tools are used.
3. **A local ffmpeg backend besides Resolve.** Resolve stays the decided editor. The local backend makes review copies and lets the chain
   run end to end without the bridge. A local render is never recorded as a Resolve timeline, so it cannot satisfy readiness criterion RC-2.
4. **New packages are owned by `claude:repository-coordinator`.** CI requires an owner entry for every package. Lukas may reassign them.
5. **Packages with an UNRESOLVED owner are only imported**, never edited (`creator_state`, `media_analysis`, `speaker_attribution`).

## Recovery

`gh pr list`, `git worktree list` and the ACTIVE tasks above show the state. A lane without a pull request may
exist only in its local worktree, possibly uncommitted: run `git status` in every lane worktree first and never remove one with uncommitted
files. Continue there; the task's acceptance criteria are the definition of done.

## Log

- 02:43 start. PR #262 merged: T-RSV-002 released (its live checks stay open), nine tasks claimed.
- CI on #113 failed only on the missing owner entry. The merge gate refuses a registry-only change of owners, while protocol section 18 gate 3
  allows it with an independent review, so the entries are added in a reviewed pull request.
- The November approval of #113 is bound to diff `967fdd465aca7649`. Version 0.2 changed the diff, so it needs a new review.
- 03:05 to 04:10: the account's usage limit stopped Main and all subagents. Their uncommitted files stayed in the worktrees and work resumed there.
- T-PRD-002 was split from T-PRD-001 (#263), because the ownership entries must be on `main` before the pipeline's own tests can exist.
- The independent review of edit plan 0.2 (#113) found nine blocking defects, for example: a revised plan was reported as already executed.
  Main's fixes, with regression tests, are in `bc9e425`; the re-review was still open when this was written. Five lanes had merged the
  unfixed version before that, so each of them must merge the fixed one and pass its own review against it.
- 04:45 to 09:10: the usage limit stopped all work again. About ten subagents at once had used up a five-hour window in about 35 minutes;
  after that no more than four ran at a time.
- Merged through the gate: #262, #263, #265 (records and ownership), #113 `edit_plan`, #264 `research_providers`, #269 `asset_sources`,
  #267 `editor`, #270 `timeline_assembly`, #271 `local_render`, #268 `short_form`, #272 `transcription_engines`.
- What the independent checks found (fixed with tests; for `quality_control` and `production` on their branches, not merged):
  - `quality_control` passed a render with the wrong content. The new content check then found that `local_render` placed sound of 44.1 kHz
    originals wrongly (0.22 s off at a seek of 2.5 s), which the renderer's own review had missed.
  - `short_form` could caption words the brief never contained, and at ordinary speaking rates its captions left the safe area.
  - `production` dropped speech when an annotations file marked nothing, crashed instead of explaining a failed check, could not start
    the live Resolve adapter, and left an old video in place after a failed new run.
- Demonstration on a 67 s synthetic English voice, recognised by a local Whisper `base` model: the pipeline ran from the folder to a
  checked file, and with marked moments also to one vertical short. Live research returned 15 sources in 5 requests; a Commons search returned nothing.
- Resolve was not running and its bridge port was closed at 09:17, so nothing was run against the real Resolve.
- 10-minute synthetic 1080p recording (116 lines, captions on, busy machine): planned in 36 s, first review copy rendered in 6 min, the
  first check took 9 min, 21 min in all. It ended with `QC_FAIL`, correctly: the editor left the single word "nož." in a caption of 0.28 s
  (`CAPTION_FLASH`), and the correction round did not repair it.
- About 10:25 to 14:10: the usage limit stopped all work a third time, so the 11:30 deadline passed during the stop. Afterwards only
  finished work was saved and #272, approved at 10:18, was merged. Nothing new was started.

## Remaining work, in this order

1. `editor`: do not leave a caption of one short word; spread the words of a line over its captions. Test: no caption under 0.5 s on a
   long captioned plan. Until then a long video with captions can be refused by quality control.
2. T-QC-001 (#266): the branch holds an unreviewed fix for a false blocker (`TEXT_NOT_VISIBLE` for a visible caption on a mid-grey
   background). Finish it, measure the time on a 10-minute plan, get a new review.
3. T-PRD-001: merge main and the finished T-QC-001 into the branch, run `test_production.py` and `test_production_e2e.py`, open the pull request,
   get a review, merge. Two early reviews found 11 blocking defects; all have fixes with tests, and the fixes for the last three have not been reviewed.
4. Set M-LFE-01, M-LFE-02, M-CRD-02 and M-HRD-01 to IN_PROGRESS once T-PRD-001 is on `main`.
5. Close the finished tasks (each from its own branch) and release their claims.
6. Live Resolve: `timeline_assembly` on a disposable project. Needs Lukas to start the bridge.

Smaller findings: `short_form` raises on a `material` of the wrong type; `local_render` warns about decoding errors on healthy open-GOP
and MPEG-TS files; `creative_director` can refuse its own brief when a cold open is also a callback's payoff; `save_transcript` compares creation times.

## State at the end (OBSERVED 14:26)

- `main` at `5467e38006ce`, 11 mission pull requests merged. Full suite there: 4158 tests, 0 failures, 5 skipped.
- Pushed, not merged: T-QC-001 (`749d1f5`, 54 tests pass, not reviewed) and T-PRD-001 (`e114419`; 25 unit tests and the Resolve hand-over test pass; the
  complete end-to-end file last passed, 7 of 7, before the final fixes).
