# Handoff: research mission of 2026-12-25 and recovery mission of 2026-12-26

**Canonical handoff.** Updated 2026-12-26, 04:22 (Europe/Zagreb). GitHub, `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.
The log of the running mission, with one entry for every review cycle, is `LOG-2026-12-26.md` in this folder.

## The mission (REPORTED: from the text Lukas gave the session on 2026-12-26)

- Until 2026-12-27, 09:30 (Europe/Zagreb): recover the work that was cut off, finish the open pull requests, take over the WIP branches, make the Research Agent reliable with a daily collection, connect it to production, work off known defects, test the final state, and end with a report.
- Limits: everything through task branches, CI and an independent review; no push to `main`, no force-push; no second Main or Supervisor; nothing deleted that is not committed; `Research/topics/store` and `Projects/` are user data and stay on this computer; no real footage and no change in Resolve; what needs a decision of Lukas waits for Lukas.

## State (OBSERVED 2026-12-26, 04:20)

- The Development Supervisor has been stopped since 2026-11-22: no authoritative Main, no lock. One interactive session acts as Main. The Supervisor was not started, because it would create a second Main.
- `main` is `3a948c2`; the main folder is on the same commit.

| PR | What | State |
|---|---|---|
| #311 T-PRD-004 part 2 | the pipeline calls story signals, platform checks, costs, subject detection, the research report | MERGED `14138ef` |
| #315 | task T-RSR-005 | MERGED `aaba5ec` |
| #313 T-RPK-001 | `research_package` | MERGED `e91986f` |
| #314 T-OPS-001 | dashboard, smaller findings | MERGED `ec9d55a` |
| #312 T-RDR-001 | `topic_radar` | MERGED `c5cbdf2` |
| #317 T-RSR-005 | questions for a size need a quote with a number | MERGED `7b8aa43` |
| #318 T-TSR-001 | daily collection started by Windows | MERGED `3a948c2` |
| #319 T-PRD-004 part 3 | `production start --research FOLDER` | CI passed; first review running; behind `main` |
| #320 T-RPK-001 part 2 | questions for a size, `check` compares the parts | first review asked for changes; repaired, second review running; goes in after #319 |
| #316 T-OVN-002 | these records | first review asked for changes; they are in this version |
| #321 T-STA-001 | `FileLock` of `creator_state` | draft, a proposal; only Lukas decides |
| #34, #31 | Creator DNA core (conflicts with `main`), 10 lines of rules for ChatGPT | not of this mission; Lukas decides |

## Daily collection (OBSERVED 2026-12-26, 04:15)

Active. One entry in the Task Scheduler of Windows, "CreatorStudio topic collection", 12:00 and 20:00 local time, running the code of the main folder with the store `Research/topics/store`.
It was started once through Windows after it was made: all 16 sources delivered, 1060 lines in `items.jsonl` instead of 505, and the old lines are unchanged. A start by the clock itself has not been seen yet.
Check it from the main folder: `cd orchestrator; python -B -m topic_sources schedule status` (exit 1 = a problem). Turn it off: `schedule off`; the store stays.

## Next, in this order

1. Merge #319, then #320, when they are approved. After each merge the next branch takes over `main`, `dev_supervisor.testreq run --task <id>` runs again, and the check must pass.
2. Branch `task/t-rsr-005-report` (`9b7854b`, tests pass, no pull request yet): README of `source_reading`, "created" instead of "published" for reference works. It needs the owned paths of these records on `main`.
3. The whole orchestrator test suite on the final `main`.
4. After 12:00 and 20:00: read `schedule status` to see that the clock started it.

`wip/t-rsr-005-numbers` and `wip/pm-integration` are taken over by #317, #319 and #320. `wip/t-prd-004-b` is superseded by #311. None is deleted.

## Data that exists only on this computer

- `Research/topics/store/` and `Projects/` in the main folder are ignored by Git. A copy of 2026-12-26 01:33, compared by hash, is in `../CreatorStudio-worktrees/_backup-local-data-2026-12-26-0133`.
- `../CreatorStudio-worktrees/_preserved-2026-12-26/` holds the uncommitted work of older worktrees; see below. Its folder `live-run-2026-12-25` holds the live run: the finished project with its state,
  `REPORT.md` and `long_form.mp4`, and the research packages (233 files, compared with the originals, which lay in a temporary folder).

# Older parts that still hold (2026-12-25)

### WIP branches

- On GitHub: `wip/t-rsr-005-numbers`, `wip/pm-integration` (both taken over), `wip/t-prd-004-b` (the earlier part 2; #311 is the reviewed version, so do not merge the wip branch over it).
- Only on this computer: `wip/t-dna-002-impl` (2 commits), `backup/t-ast-001-pre-rebase` (2), `backup/t042-full` (1), `backup/regression-2026-12-25` (6 merge commits of the detached `regression-2026-12-25` worktree; the branch was created at the close of that session).

### Uncommitted and local-only work

Left where it was. No worktree or branch was deleted or changed. A copy is in `../CreatorStudio-worktrees/_preserved-2026-12-26/` (same disk, not on GitHub, because the repository is public and this content was not reviewed for publishing):

- `local-only-commits.bundle`: the local-only branches above (needs a clone of this repository).
- One folder per dirty worktree with `BASE_HEAD`, `tracked.patch` and `untracked/`:
  - `dev-supervisor-main-terminal-host`: about 3,400 uncommitted lines (main terminal host, its tests and notes). They differ from the files on `main`; whether anything is still wanted was not checked.
  - `t-gov-003-final-closeout`: uncommitted edits of four registry files (old closeout).
  - `review-*` (11 worktrees), `smoke-prod-worker`: untracked review comments and one script, one hook result.
  - `CreatorStudio` (main folder): `ORBIT_MIGRATION_INVENTORY.md`, untracked.
- `%TEMP%/pr124` shows 336 deleted files and no other change (probably a temp cleanup). Everything there is committed, so nothing was copied.

### Not preserved

- The partial work of the cut-off reviewers.

## Evidence

- TESTED offline: every package by its own tests; the whole chain in `test_production_e2e.FromSourcesToTheProject` (14 tests, on #319 with #312 merged in).
- OBSERVED live once: 13 of 14 sources gave 505 items; the radar made 487 topics and put a story of three publishers first for matching interests; a package on it was built (invented chooser) and taken over
  into a project with generated footage, which ended with a checked video in 45 s.
- A review compared all 55 quotes of two live packages with their stored pages: word for word right.
- NOT TESTED: history over days (growth, spike, evergreen on real data), Croatian research sources live, real footage, live Resolve, the real people-detection model inside the pipeline, the Electron window.
- The complete regression was not run on the final tree.

## Decisions for Lukas

1. (Settled: the text of the mission asks for the daily collection; #318.)
2. People detection: install `onnxruntime`, `numpy` and the YuNet model file (230 KB, MIT)? Without them the framing follows movement.
3. YouTube Data API or Reddit API: both need a key or login. Their feeds are forbidden by robots.txt and are not read.
4. `FileLock` in `creator_state` does not catch a rare PermissionError on Windows (23 in 12376 tries of three processes at once; none in 16958 with the change). The package has no owner. The change with tests is ready as draft #321 (T-STA-001): merge it or name an owner?
5. #34 and #31: finish or close. The gate `G-FIRST-REAL-VIDEO` is `PENDING`.

## Known smaller defects

- #311: in projects finished before it, `set prices=` does not open `completion` again; the wording "at least less than 0.01".
- `source_reading` can still print a creation date as "published" in `research/report.md`.
- `source_reading`: "about ninety years old" loses to sentences with a digit; a year at the start of a sentence counts as a number.
- `topic_sources schedule status`: a source with a pause of more than 36 hours drops off the list of failures; a crash with result 1 is hidden by a later run by hand; an entry that Windows never started shows
  no problem, only `last_start never`.
- `jobs`: file names behind a folder called Home or Users can be hidden in an error text.
