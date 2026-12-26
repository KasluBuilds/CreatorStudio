# Handoff: research mission of 2026-12-25 and recovery mission of 2026-12-26

**Canonical handoff.** Updated 2026-12-26, 02:05 (Europe/Zagreb). GitHub, `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.
The log of the running mission, with one entry for every 90 minutes, is `LOG-2026-12-26.md` in this folder.

## State (OBSERVED 2026-12-26, 02:00)

- The Development Supervisor has been stopped since 2026-11-22: no authoritative Main, no lock. One interactive session acts as Main. The Supervisor was not started, because it would create a second Main.
- `main` is `e91986f`.

| PR | What | State |
|---|---|---|
| #311 T-PRD-004 part 2 | the pipeline calls story signals, platform checks, costs, subject detection, the research report | MERGED `14138ef` |
| #315 | task T-RSR-005 | MERGED `aaba5ec` |
| #313 T-RPK-001 | `research_package` | MERGED `e91986f` after a second review |
| #312 T-RDR-001 | `topic_radar` | third review asked for |
| #314 T-OPS-001 | dashboard, smaller findings | third review asked for |
| #317 T-RSR-005 | questions for a size need a quote with a number | second review asked for |
| #316 T-OVN-002 | these records | - |
| #34, #31 | Creator DNA core (conflicts with `main`), 10 lines of rules for ChatGPT | not of this mission; Lukas decides |

## Next, in this order

1. Merge #312, #314 and #317 when they are approved. After each merge the next branch takes over `main`, `dev_supervisor.testreq run --task <id>` runs again, and the check must pass.
2. T-PRD-004 part 3 (`production start --research <package>`), commit `991c05d` on `task/t-prd-004-integration`, tests pass; it needs #312 first. Its change of `RESEARCH.md` belongs to T-RPK-001.
3. T-RPK-001 part 2: the number rule for key quotes (`b3f9b01` on `wip/pm-integration`) and the smaller findings of the review of #313.
4. T-TSR-001 part 2: a daily collection started by Windows. Until it runs there is no history and no trend.
5. T-STA-001 is only registered: `creator_state` has no owner.

`wip/t-rsr-005-numbers` and `wip/pm-integration` are taken over by the branches above except for what points 2 and 3 name. `wip/t-prd-004-b` is superseded by #311. None is deleted.

## Data that exists only on this computer

- `Research/topics/store/` and `Projects/` in the main folder are ignored by Git. A copy of 2026-12-26 01:33, compared by hash, is in `../CreatorStudio-worktrees/_backup-local-data-2026-12-26-0133`.
- `../CreatorStudio-worktrees/_preserved-2026-12-26/` holds the uncommitted work of older worktrees; see below.

# Older parts that still hold (2026-12-25)

### WIP branches

- On GitHub: `wip/t-rsr-005-numbers`, `wip/pm-integration` (see "Next" above), `wip/t-prd-004-b` (the earlier part 2; #311 is the reviewed version, so do not merge the wip branch over it).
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
- The research packages and generated project of the live run: not found under `Research/`. Only the results written below remain.

## Evidence

- TESTED offline: every package by its own tests; the whole chain in `test_production_e2e.FromSourcesToTheProject` (on `wip/pm-integration`; the version on `task/t-prd-004-integration` needs #312).
- OBSERVED live once: 13 of 14 sources gave 505 items; the radar made 487 topics and put a story of three publishers first for matching interests; a package on it was built (invented chooser) and taken over
  into a project with generated footage, which ended with a checked video in 45 s.
- A review compared all 55 quotes of two live packages with their stored pages: word for word right.
- NOT TESTED: history over days (growth, spike, evergreen on real data), Croatian research sources live, real footage, live Resolve, the real people-detection model inside the pipeline, the Electron window.
- The complete regression was not run on the final tree.

## Decisions for Lukas

1. (Settled on 2026-12-26: Lukas asked for the daily collection; see point 4 above.)
2. People detection: install `onnxruntime`, `numpy` and the YuNet model file (230 KB, MIT)? Without them the framing follows movement.
3. YouTube Data API or Reddit API: both need a key or login. Their feeds are forbidden by robots.txt and are not read.
4. `FileLock` in `creator_state` does not catch a rare PermissionError on Windows (once in 10118 tries). The package has no owner, so it was not changed (T-STA-001 is registered).
5. #34 and #31: finish or close. The gate `G-FIRST-REAL-VIDEO` is `PENDING`.

## Known smaller defects

- #311: in projects finished before it, `set prices=` does not open `completion` again; the wording "at least less than 0.01".
- `source_reading` can still print a creation date as "published" in `research/report.md`.
- NASA's feed was refused in the live run; whether the later fix helps is not known.
