# Handoff, mission of 2026-12-25 afternoon

State at 23:15 (OBSERVED). `main` is `61f6d33`. The mission is **not complete**: the usage limit stopped it from 15:03 to 18:10 and from about 18:49 to 23:10.
GitHub, `PROJECT_STATUS.json` and `ACTIVE_TASKS.json` win where they disagree with this file.

## Merged

| PR | What |
|---|---|
| #308, #310 | tasks, owners of the new packages, mission record |
| #306 | job dashboard; the viewer reads the state only under the project's own lock. Reviewer's test: 0 of 1024 writes failed beside three viewers |
| #309 | `topic_sources`: 14 sources switched on, health per source, append-only store |

## Open, all with a green check, in the order to merge

| PR | State | Next |
|---|---|---|
| #311 T-PRD-004 part 2 | APPROVED (second review), all required suites passed on `2fd61f2` (286 tests) | merge first, then nothing has to be repeated for it |
| #312 `topic_radar` | first review asked for changes; fixes pushed, 37 tests | second review was cut off: ask again |
| #313 `research_package` | first review asked for changes; fixes pushed, 34 tests | second review was cut off: ask again |
| #314 dashboard, smaller findings | 35 tests | review was cut off: ask again |
| #315 task T-RSR-005 | registry only, needs no review | merge |

After each merge the next branch must take over `main`, run `dev_supervisor.testreq run --task <id>` and pass the check again.

## Saved, not yet a pull request

- `wip/t-rsr-005-numbers`: the number fix in `source_reading/statements.py` with 5 tests, and three README corrections. Goes onto `task/t-rsr-005-numbers` after #315.
- `wip/pm-integration`: all branches joined as of 18:43. Its own commits:
  - `f249377` and the changes of merge `69bf076`: `production start --research <package>` takes a finished research package over; a test of the whole chain; the documentation of that way. For T-PRD-004 after #311, #312 and #313.
  - `b3f9b01`: the part of the number fix in `research_package`. It conflicts with #313 in `suggest.py`: keep the version of #313, which removed the "test" suggestion.

## Evidence

- TESTED offline: the tests named above; the whole chain in `test_production_e2e.FromSourcesToTheProject` (on `wip/pm-integration` only).
- OBSERVED live once: 13 of 14 sources gave 505 items; the radar made 487 topics and put a story of three publishers first for matching interests; a package on it was built (invented chooser) and taken over
  into a project with generated footage, which ended with a checked video in 45 s.
- A review compared all 55 quotes of two live packages with their stored pages: word for word right.
- NOT TESTED: history over days (growth, spike, evergreen on real data), Croatian research sources live, real footage, live Resolve, the real people-detection model inside the pipeline, the Electron window.
- The complete regression was not run on the final tree.

## Decisions for Lukas

1. A daily run of `topic_sources collect`: without it there is no history and no trend. Nothing starts it now. The first collection lies in `Research/topics/store` of the main folder (ignored by Git).
2. People detection: install `onnxruntime`, `numpy` and the YuNet model file (230 KB, MIT)? Without them the framing follows movement.
3. YouTube Data API or Reddit API: both need a key or login. Their feeds are forbidden by robots.txt and are not read.
4. `FileLock` in `creator_state` does not catch a rare PermissionError on Windows (once in 10118 tries). The package has no owner, so it was not changed.

## Known smaller defects

- #311: in projects finished before it, `set prices=` does not open `completion` again; the wording "at least less than 0.01".
- `source_reading` can still print a creation date as "published" in `research/report.md`.
- NASA's feed was refused in the live run; whether the later fix helps is not known.
