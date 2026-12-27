# Handoff: research mission of 2026-12-25 and recovery mission of 2026-12-26

**Canonical handoff.** Updated 2026-12-27, 01:25 (Europe/Zagreb). GitHub, `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.
The log of the running mission, with one entry for every review cycle, is `LOG-2026-12-26.md` in this folder.

## The sprint of 2026-12-26, 16:33 to 23:55 (newest part; the sections after it are of 12:15)

Assignment, the ten Orbit checks with their evidence, tasks and sources: `SPRINT-2026-12-26.md`. Every step: `LOG-2026-12-26.md`.

- `main` is `2acbf0b` plus the records after it. **Feature development is stopped** (decision of Lukas, 2026-12-27) until the first real recording. The complete suite on this code: 85 files, 4865 tests, 0 failing (`E-PRD007-UNIT-2026-12-27`). The one before it on `2775ec2`: 4860 tests, 0 failing. Evidence `E-SPR-UNIT-2026-12-26`, which also names one unexplained failure in `test_shots` in an earlier run.
- New packages: `reference_analysis` (records of how videos are edited) and `asset_hunt` (from something a reference shows to a licensed file in quarantine). `production` can use both by the settings `references=` and `asset_library=`.
- Orbit: nine of its ten checks are tested or verified by program. Check 4 is partial: no live worker ran behind the view.
- Only on this computer, ignored by Git: `Research/references` (15 records), `Research/digests/2026-12-26` (five topics for Croatian viewers), `Assets/library`, `Assets/hunts`, `Assets/generated`.

Next, in this order:

1. Lukas looks at the three files that wait for approval, listens to the music, and approves or rejects them with `asset_hunt` (its `README.md`). No program and no assistant may do this for him.
2. Lukas watches one or two of the five registered YouTube videos and writes down what he sees with `reference_analysis observe`.
3. The first real recording, by `AI_Creator_Studio_Documentation/REAL_FOOTAGE_TEST.md`.
4. Nothing else is planned before that recording. `T-PRD-007` (#347) is done: the run names library files that fit but wait for approval.

New decisions for Lukas: may programs use the search of Openverse although its robots.txt closes the search addresses (not used since that was noticed), and is the documented interface of Wikimedia Commons fine although its robots.txt closes it to crawlers (used)? A key for the YouTube Data API would give real view counts.

## The mission (REPORTED: from the text Lukas gave the session on 2026-12-26)

- Until 2026-12-27, 09:30 (Europe/Zagreb): recover the work that was cut off, finish the open pull requests, take over the WIP branches, make the Research Agent reliable with a daily collection, connect it to production, work off known defects, test the final state, and end with a report.
- Limits: everything through task branches, CI and an independent review; no push to `main`, no force-push; no second Main or Supervisor; nothing deleted that is not committed; `Research/topics/store` and `Projects/` are user data and stay on this computer; no real footage and no change in Resolve; what needs a decision of Lukas waits for Lukas.

## State (OBSERVED 2026-12-26, 12:10)

- The Development Supervisor has been stopped since 2026-11-22: no authoritative Main, no lock. One interactive session acts as Main. The Supervisor was not started, because it would create a second Main.
- `main` is `fa354c2` (its code is that of `d1161e1`; #326 changed records only); the main folder is on the same commit. Every development pull request of the mission is merged; its six feature tasks are COMPLETED.

| Part | Pull requests |
|---|---|
| Production: story signals, platform checks, costs, subject detection, research report, `production start --research FOLDER` | #311 `14138ef`, #319 `b8f362b` |
| `research_package` | #313 `e91986f`, #320 `5030418`, #324 `84235c6` |
| `topic_radar` | #312 `c5cbdf2` |
| `source_reading`: questions for a size, "created" for reference works | #315 `aaba5ec`, #317 `7b8aa43`, #323 `fa0574b` (#322 was the same from a branch the gate does not accept; closed) |
| `topic_sources`: daily collection, its status, identity of items | #318 `3a948c2`, #325 `d1161e1` |
| Dashboard, smaller findings | #314 `ec9d55a` |
| Records | #316 `4b27e2d`, #326 `fa354c2` |

Open, and only for Lukas: #321 (draft: `FileLock` of `creator_state`), #34 (Creator DNA core), #31 (10 lines of rules for ChatGPT).

## Daily collection (OBSERVED 2026-12-26, 12:10)

Active. One entry in the Task Scheduler of Windows, "CreatorStudio topic collection", 12:00 and 20:00 local time, running the code of the main folder with the store `Research/topics/store`.
It was started twice through Windows by hand, at 04:14 and, with the code of #325, at 05:13. The first start asked all 16 sources and all delivered. The second asked the 6 that were due, and all 6 delivered; the other 10 kept their result. `items.jsonl` grew from 505 to 1060 to 1363 lines, and the older lines are unchanged each time.
**The clock itself started it at 12:00 on 2026-12-26**, with the code of `fa354c2`: all 16 sources were due and delivered, 554 observations, finished after 70 s, exit code 0. `items.jsonl` has 1917 lines; the 1060 lines of the copy of 05:04 are unchanged. The next start is at 20:00.
The computer has to be on.
Check it from the main folder: `cd orchestrator; python -B -m topic_sources schedule status` (exit 1 = a problem). Turn it off: `schedule off`; the store stays.

## Next, in this order

1. Now and then: read `schedule status` to see that the collection still works.
2. The decisions of Lukas below; then a first real recording by `AI_Creator_Studio_Documentation/REAL_FOOTAGE_TEST.md`.
3. A research package on a topic that Lukas really chose. The program refuses a chooser that is not a named person, and none was invented. From `orchestrator/` in the main folder, with new folders outside the repository:
   `python -B -m topic_radar report --store ../Research/topics/store --interest "<interest>" --out <A>` (name exact interests, not "science"; see the smaller defects), then
   `python -B -m topic_radar choose --report <A>/report.json --topic <id> --angle "..." --audience "..." --question "..." --by "human:<name>" --out <choice.json>`, then
   `python -B -m research_package build --choice <choice.json> --out <B>`, then `python -B -m production start <footage folder> --research <B>`.

`wip/t-rsr-005-numbers` and `wip/pm-integration` are taken over by #317, #319 and #320; `task/t-rsr-005-report` by #323. `wip/t-prd-004-b` is superseded by #311. None is deleted.

## Data that exists only on this computer

- `Research/topics/store/` and `Projects/` in the main folder are ignored by Git. A copy of 2026-12-26 01:33, compared by hash, is in `../CreatorStudio-worktrees/_backup-local-data-2026-12-26-0133`, a second one of 05:04, after the first scheduled start, in `_backup-local-data-2026-12-26-0505`.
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

- TESTED offline: every package by its own tests; the whole chain in `test_production_e2e.FromSourcesToTheProject` (2 of the 14 tests of that file, on #319 with #312 merged in).
- OBSERVED live once: 13 of 14 sources gave 505 items; the radar made 487 topics and put a story of three publishers first for matching interests; a package on it was built (invented chooser) and taken over
  into a project with generated footage, which ended with a checked video in 45 s.
- A review compared all 55 quotes of two live packages with their stored pages: word for word right.
- OBSERVED live on 2026-12-26 (code of #324, no package made): `source_reading read` opened eight public pages for a Croatian and an English topic and named the question that had no answer. It still quotes "unimaginable five years ago" for "How long does it take to sequence a genome?"; the rule of `research_package`, tried by hand on these quotes, does not count it as a time. The rule was not seen in a live package.
- TESTED on 2026-12-26: the commands of `REAL_FOOTAGE_TEST.md` on the code of `d1161e1`, with a generated recording of 64 s and a transcript file, in a scratch worktree: a checked `long_form.mp4` in 63 s, the original unchanged, no short (its one idea was rejected).
  The recipe of its part 1 was rehearsed with an English computer voice and Whisper `small` (without the hands, on a test picture): 59 s became a checked video of 38.8 s in about 90 s of computing, the pause of 4 s was shortened,
  the sentence started twice was kept and suggested. With a sentence at 43 characters per second, faster than people talk, quality control stopped the run (`QC_FAIL`, captions unreadable) and Whisper changed its words.
  A Croatian transcript with a recording and a transcript file whose names have Croatian letters: checked video, captions with the right letters (three pictures looked at).
- NOT TESTED: history over days (growth, spike, evergreen on real data), a live research package from Croatian sources (two Croatian pages were read live), real footage, live Resolve, the real people-detection model inside the pipeline, the Electron window.
- TESTED: the complete suite on the code of `main` `d1161e1` (the same tree, run on `8624e6a`): 82 files, 4795 tests, 6 skipped, 0 failing, 656 s. Evidence `E-RSR-UNIT-2026-12-26`.

## Decisions for Lukas

1. (Settled: the text of the mission asks for the daily collection; #318.)
2. People detection: install `onnxruntime`, `numpy` and the YuNet model file (230 KB, MIT)? Without them the framing follows movement.
3. YouTube Data API or Reddit API: both need a key or login. Their feeds are forbidden by robots.txt and are not read.
4. `FileLock` in `creator_state` does not catch a rare PermissionError on Windows (23 in 12376 tries of three processes at once; none in 16958 with the change). The package has no owner. The change with tests is ready as draft #321 (T-STA-001): merge it or name an owner?
5. #34 (T-DNA-002): in a trial merge on `main` the code merges cleanly, only four registry files conflict, and 510 related tests pass. #31 merges without a conflict; nobody reviewed its content. Finish or close? The gate `G-FIRST-REAL-VIDEO` is `PENDING`.

## Known smaller defects

- `test_shots`: one failure in one of two complete runs on 2026-12-26 (publishing a run folder after a failed attempt); not seen again in 123 repeats, cause not known.
- `production`: a library file approved after the asset stage has finished is used only when that stage is opened again; two verb forms of one word can count as two words; words decide, not what a picture shows.
- The warning about waiting files (#347): two verb forms count as two words; the matched search words are printed as they are, only titles are cleaned; a file approved by another way than `asset_hunt`, with its watermark never checked, is described as changed after approval.
- `asset_hunt`: a false licence statement at the source passes the program (a studio film marked CC0 was found). That is why a person approves every file.

- #311: in projects finished before it, `set prices=` does not open `completion` again; the wording "at least less than 0.01".
- `source_reading`: "about ninety years old" loses to sentences with a digit; a year at the start of a sentence counts as a number.
- `topic_sources schedule status`: after `schedule on` with another store it calls the last start unfinished until the next one.
- `topic_radar`: interests are compared by words, also with the summary of an item. A broad interest ("science") put three picture-of-the-day posts of NASA first, because their standard text contains the word (seen on the real store on 2026-12-26).
- `research_package`: a time counts for every "how long" question, also when it belongs to something else in the sentence; "prije" with a longer phrase can hide a time, and "a fortnight" is not known.
- `production start`: `--research` together with `--set research_package=` is not checked at the start; the run then stops with a clear message.
- `jobs`: file names behind a folder called Home or Users can be hidden in an error text.
