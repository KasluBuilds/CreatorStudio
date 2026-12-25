# Handoff of the overnight mission, 2026-12-25

Labels: **implemented** (code with unit tests), **integrated** (called by the pipeline, on generated media), **live** (used with the real service or tool),
**simulated** (a stand-in took part), **waiting** (needs Lukas). Nothing of this mission is VERIFIED. No real footage, no live Resolve and no live
Supervisor worker was used. Live were GitHub, ffmpeg and a few requests on neutral topics to the open sources of `source_reading` (24) and `trends` (14).

## In one paragraph

The pipeline of 2026-12-24 is sturdier: it frees its own lock after a crash, measures the speed of speech correctly, and passes ten end-to-end cases with
generated recordings. Five new packages stand beside it: checks of files, trends, key moments, people in the picture and costs. **They work on their own; the
pipeline does not call them yet.** Connecting them is the next development step and is half done on a branch. Research and the creator's preferences, which the
pipeline already calls, can do more now, but the pipeline does not use the new options yet.

## State

- Tested state of `main`: `3358d85`; after it only this record (#307). 4603 tests in 77 files without a failure (6 skipped), 608 s, among them 21 end-to-end tests with real ffmpeg. Desktop: 117 pass.
- Progress by the present rule: 67.1 % implementation, 26.4 % verification, unchanged. The new packages belong to milestones that were already started, and
  that rule counts each of those as one half however much is added. No weight and no rule was changed. The finer scale proposed on 2026-12-24 still waits for Lukas.
- The mission stood still twice because of the account's usage limit (01:28 to 08:12 and 08:50 to 13:10). No work was lost.

## Merged

| Pull request | Task | What it gives | State |
|---|---|---|---|
| #295 | T-OVN-001 | 16 finished tasks closed, eleven registered, roadmap Phase 1 reconciled | records |
| #296 | T-DEV-077 | the Supervisor's test runner keeps the reason when it fails | implemented |
| #298 | T-UPL-001 | `upload_checks`: incoming files before ingestion, a copy with a constant frame rate, finished files against the limits of the platforms | implemented |
| #299 | T-PRD-004, part 1 | run lock that frees itself after a crash, corrected speech speed in quality control, matrix of generated recordings | integrated |
| #304 | T-CST-001 | `costs`: a ledger; prices are entered by a person, never assumed | implemented |
| #301 | T-DNA-004 | `creator_preferences`: a profile with confidence and conflicts, confirm, reject, limit | implemented; the settings part is integrated |
| #300 | T-CRV-001 | `story_signals`: why a line may matter, and a question when two takes differ in any word | implemented |
| #297 | T-RSR-004 | research with news, optional general search, PDFs and a readable report | integrated for search, reading and PDFs (when `pymupdf` is installed); news, general search and the report are implemented |
| #303 | T-PPL-001 | `subject_detection`: people found and followed, nobody identified; needs a model file | implemented |
| #302 | T-TRD-001 | `trends`: measured interest, no invented reasons | implemented |
| #305 | T-DEV-080 | a trial of the Supervisor on a copy of this repository; clearer provider errors | simulated |

Every change was reviewed by an agent that did not write it. Findings that were fixed before the merge: a news outage reported as falling interest; "AI video"
measured as "video"; two sentences with opposite meaning taken for two takes of one; a trial that could reach the source repository when `GIT_DIR` was set.

## Not merged

- **#306, job dashboard (T-OPS-001).** Works, but on Windows its reading of `project_state.json` can make a running production's own write fail (8 of 292
  writes under constant reading). The clean fix is a short retry in `creator_state.util.atomic_write_text`. That package has no owner: decision by Lukas.
- **T-PRD-004, part 2**, branch `wip/t-prd-004-b`, pushed, no pull request. It also contains
  `orchestrator/jobs/` and `test_jobs.py` from #306 (commit 1b1a17a): **take them out before opening a pull request** as long as #306 is not merged. Written: story signals, research report, platform checks and costs in the
  pipeline. Missing: subject detection for the shorts (a setting for the model file; an error of the detector must not stop the run), preferences that a
  person set aside, variants per platform, the documents `PRODUCTION_PIPELINE.md` and `QUALITY_CONTROL.md`, a measurement of the running time.
- #31 and #34 belong to others and were not touched.

## Supervisor

- **Shown, simulated:** on a copy of the real repository with real git, the production driver took three tasks from selection to a merged and closed record through all nine
  gates. It got over a 503 (change of route), a killed worker, failed tests and a rejected review. One run by hand took 1 min 51 s; three merge commits, the canonical repository unchanged.
- **Not shown:** live workers (`--workers live` was never started), a live provider error, real pull requests and CI under the driver.
- It is not running. Lukas starts it from his own PowerShell. The worker limit of a run is set by its configuration (`WORKER_CYCLE.md`).

## Known defects and limits

- In no test did upright phone footage become a short.
- `story_signals` finds 5 of 12 key lines in held-out made-up transcripts. A line that breaks off inside a number ("pet", "petnaest") is taken for the beginning of the other.
- `creator_preferences`: withdrawing an older `reject` brings a rule back although a newer `reject` denies it. Names in remarks are not checked for personal information.
- The Creative Director can refuse a transcript with "payoff comes before its setup". Seen once in a random test of 1500 made-up transcripts while
  `story_signals` was built; that test is not in the suite.
- `costs` refuses long project names in mixed upper and lower case because they look like keys.
- `source_reading`: in a PDF with two reference lists the first can be quoted. Not tested: scientific PDFs from real sources, a scanned PDF.
- The run lock is tested on Windows only.

## Acceptance: what Lukas does, in this order

1. Record 2 to 3 minutes as described in `AI_Creator_Studio_Documentation/REAL_FOOTAGE_TEST.md`, copy the file to `Incoming/real-test-1/camera/`, keep a second copy, and
   say: "You may use `Incoming/real-test-1` for the test".
2. The session runs section 3 of that page. It starts with `python -B -m upload_checks incoming ..\Incoming\real-test-1`.
3. Watch the result and answer the table in section 4. Your remarks go into `creator_preferences`.
4. In Resolve, open `MCP_COMPATIBILITY_TEST`, then Workspace > Scripts > `resolve_bridge`, and say that the bridge is running.
5. The session runs `RESOLVE_LIVE_TEST.md` on new, disposable projects with generated media.
6. Every defect becomes a test with generated media, then a fix.

## Decisions that need Lukas

1. An owner for `creator_state` (blocks #306), `media_analysis` and `speaker_attribution`.
2. Q11: which speech engine until J.A.R.V.I.S. supplies Croatian; Q22: how files with a changing frame rate are handled by default.
3. Whether the model file for `subject_detection` may be used, and which general search service, if any (possible costs).
4. CC BY-SA pictures, loudness, preference thresholds, milestone weights and the finer scale, pull request #34.

## Continue the development

```powershell
cd <repository>; git pull --ff-only; gh pr list
cd ..\CreatorStudio-worktrees\t-prd-004-b; git status; git fetch; git merge origin/main
```

Then take the files of #306 out, finish part 2 as listed above, run `test_production.py`, `test_production_e2e.py`, `test_production_matrix.py`, and open a pull request for T-PRD-004.
