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
