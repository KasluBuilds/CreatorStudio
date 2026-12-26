# Mission record: Research Agent, pipeline and hardening, 2026-12-25 (15:00 to 21:00 Europe/Zagreb)

Durable record. `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.

## Objective (from Lukas)

First the Research Agent: dependable discovery of topics and trends, and research that a video can be built on. Then research to talking points, part 2 of
T-PRD-004, the job dashboard (#306), hardening. Not in this mission: real footage, live Resolve, paid services, publishing, milestones to VERIFIED.

## Start state (OBSERVED 14:55 to 15:02)

- `main` at `a84f96e`, the same on GitHub. Open: #306 (changes requested, its check failed only because the branch was behind), #34 and #31 (of others).
- 15 older worktrees hold uncommitted files. None is touched.
- `wip/t-prd-004-b` merges into `main` without a conflict; what it adds beyond #306 is 6 files (story signals, research report, platform checks, costs).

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

- 15:02 Tasks registered. Main works on T-OPS-001 and T-PRD-004, three builders on the other tasks.
- 15:03 to 18:10 The account's usage limit stopped every session. Nothing was lost; little had been built.
- 18:13 Lukas: go on where it stopped, work alone until 21:00, a checkpoint every 30 minutes, no questions.
- 18:16 #306: the state is now read under the project's own lock, and results of a running stage are not opened. New review asked for.
- 18:17 Part 2 of T-PRD-004 is on `task/t-prd-004-integration` without the files of `jobs/`, which come only from #306.
- 18:20 `topic_sources` is built (#309). One live run: 13 of 14 sources answered with 505 items; NASA's answer was refused by the parser.
- 18:22 #308 (tasks) merged. The owners of the three new packages follow with this record.
- 18:30 #310 (owners, this record) merged. 18:36 #306 (dashboard, save-safety fix) merged after an approving review. 18:43 #309 (`topic_sources`) merged after a second review.
- 18:36 First real topic through the whole chain. It showed that "How large is ..." got no quote with a number; fixed on `wip/t-rsr-005-numbers`, not merged.
- About 18:49 The account's usage limit stopped all sessions until 23:10, past the end of the mission at 21:00. The checkpoints of 19:15 to 21:00 did not run.
- 23:11 Nothing new started and nothing merged after the end. Work saved on pushed branches; see HANDOFF.md.
