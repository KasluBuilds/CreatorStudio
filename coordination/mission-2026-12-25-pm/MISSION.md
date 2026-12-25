# Mission record: Research Agent, pipeline and hardening, 2026-12-25 (15:00 to 19:15 Europe/Zagreb)

Durable record. `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.

## Objective (from Lukas)

First the Research Agent: dependable discovery of topics and trends, and research that a video can be built on. Then research to talking points, part 2 of
T-PRD-004, the job dashboard (#306), hardening. Not in this mission: real footage, live Resolve, paid services, publishing, milestones to VERIFIED.

## Start state (OBSERVED 14:55 to 15:30)

- `main` at `a84f96e`, the same on GitHub. Open: #306 (changes requested, its check failed only because the branch was behind), #34 and #31 (of others).
- 15 older worktrees hold uncommitted files. None is touched.
- `wip/t-prd-004-b` merges into `main` without a conflict; what it adds beyond #306 is 7 files (story signals, research report, platform checks, costs).

## Findings that decide the design (OBSERVED, one request each)

- `robots.txt` forbids the feeds of Reddit and of YouTube channels. They are not read. Their official interfaces need a key or a login: a decision by Lukas.
- The public trend list of Google Trends (RSS) and about 15 feeds of publications in Croatian and English may be read and answered.
- #306: a handle that shares deletion does not help on Windows (685 of 788 writes failed, against 652 of 746 with a plain read). Reading while holding the
  project's own state lock does: 0 of 711 writes failed, against 849 of 1148 without it. The writer waits up to 10 s for that lock by design. So the fix
  belongs to `jobs`, and `creator_state`, which has no owner, is not changed.

## Backlog

| Task | Gives | Files |
|---|---|---|
| T-TSR-001 | sources, feeds, health per source, stored observations | `topic_sources/`, `source_reading/web.py` |
| T-RDR-001 | same story once, trend states, explained scores, topics to choose from | `topic_radar/`, `trends/` |
| T-RPK-001 | research package, outline, talking points, visual ideas | `research_package/`, `outline/`, `RESEARCH.md` |
| T-OPS-001 | job dashboard, #306 | `jobs/`, `dashboard/desktop/` |
| T-PRD-004 | the packages connected to the pipeline | `production/` and others |
| T-OVN-002 | this record, status, handoff | records |

## Rules

At most three builders at once, each in its own worktree and paths. A review by somebody who did not write the change. Merges only through
`dev_supervisor.integrate`, one after the other. Commit and push often: the account's usage limit can stop every session at once.

## How to continue after an interruption

`gh pr list`, `git worktree list`, the ACTIVE tasks, then `git status` in a task's worktree. The last log entry says what comes next.

## Log

- 15:30 Tasks registered. Main works on T-OPS-001 and T-PRD-004, three builders on the other tasks.
