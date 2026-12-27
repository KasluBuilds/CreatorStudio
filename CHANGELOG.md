# Changelog

Repository history of CreatorStudio, newest first. Entries cover what changed in **this repository**; design decisions and the
project's earlier history are in `AI_Creator_Studio_Documentation/DECISIONS_AND_OPEN_QUESTIONS.md` (section 6). The project had no version control
before `51fcd85`, so nothing earlier is listed here and nothing is reconstructed. Every merged task adds an entry (see `PROJECT_OPERATING_PROTOCOL.md`).


## 2026-12-27 — before the first real recording (`T-PRD-007`)

- `production` (#347): when the words of a library picture or clip are said and nobody has approved it, the run and `REPORT.md` say that it is not used, why, and how a person approves it. It approves nothing.
- `test_dev_claim` (#347) no longer needs an active task in the real registry.
- 85 files, 4865 tests, 6 skipped, 0 failing, 818 s. Evidence: `E-PRD007-UNIT-2026-12-27`. No milestone changed its state.

## 2026-12-26 — sprint: Orbit, reference videos, asset hunt (`T-OVN-002` and tasks)

- Orbit (#329, #342, #343): project, branch, last merge, account usage and context window are shown; files belong to one project; a task with a running and a blocked worker says both. Ten checks with their evidence are in `coordination/mission-2026-12-25-pm/SPRINT-2026-12-26.md`.
- `reference_analysis` (#330, #336, #341): records of how videos are edited, with measured, seen and concluded statements kept apart. Only openly licensed videos are loaded and measured; a YouTube video can be registered and described by a person who watched it.
- `asset_hunt` (#332, #345): from something a reference shows to a licensed file, always in quarantine until a named person approves it. A missing arrow, title bar or simple sound is made on this computer.
- `topic_sources` (#331): Google Trends for the US, UK, Bosnia and Serbia beside Croatia. `topic_radar` (#337): the list of what people search for, with day and count.
- `production` (#334, #338): notes from the reference records; approved library files whose words are said are offered to the editor, and nothing about them leaves the computer.
- 85 files, 4860 tests, 6 skipped, 0 failing, 640 s, on `2775ec2` (before #343 and #345). An earlier run on the same code had one failure in `test_shots` (publishing a run folder) that did not come back in 123 repeats; its cause is not known. Evidence: `E-SPR-UNIT-2026-12-26`.
- No milestone changed its state. No real footage, no live Resolve, no live worker; no outside file has been approved by a person. Nothing is VERIFIED by a person.

## 2026-12-25 and 26 — Research Agent and recovery (`T-OVN-002` and tasks)

- `topic_sources` (#309): public lists and feeds, health per source, a store that only grows. `research_package` (#313): from a topic a person chose to quotes, sources, outline and talking points, never a line to speak.
- `production` (#311, `T-PRD-004` part 2): calls story signals, platform checks, costs, subject detection and the research report. All optional.
- `jobs` and Orbit (#306): a dashboard of productions from the recorded state; it reads under the project's own lock; very rarely that can make a save fail once (T-STA-001). Paths in error texts are shortened (#314).
- `topic_radar` (#312): the same story once, explained trend states and scores. `source_reading` (#317): a question for a size, an age or a count needs a quote with a number.
- `topic_sources schedule` (#318): one daily collection started by Windows, with a status that asks Windows and the store. tportal and Večernji list are on.
- `production start --research FOLDER` (#319): a project starts from a finished research package, which is checked before the project is made. Follow-ups: `research_package` (#320, #324), `source_reading` (#323), `topic_sources` (#325).
- 82 files, 4795 tests, 6 skipped, 0 failing, 656 s, on the code of `d1161e1`. Evidence: `E-RSR-UNIT-2026-12-26`.
- No milestone changed its state. Tests use generated media and made-up pages, plus one live run on 2026-12-25: a collection of public sources and research packages built from public pages. Nothing is VERIFIED.

## 2026-12-25 — overnight mission: checks, research, preferences, key moments, people, costs (`T-OVN-001` and tasks)

- `production`, `quality_control` (#299, `T-PRD-004` part 1): the run lock frees itself after a crash, the speed of speech is measured from what was said, ten more cases with generated recordings are tested end to end.
- New packages, **not called by the pipeline yet**: `upload_checks` (#298), `costs` (#304), `story_signals` (#300), `subject_detection` (#303), `trends` (#302).
- `research_providers` and `source_reading` (#297): news, optional general search, PDFs, a readable report. `creator_preferences` (#301): a profile with confidence and conflicts; confirm, reject, limit.
- `dev_supervisor` (#296, #305): the test runner keeps the reason of a failure; `trial` runs the worker cycle on a copy of the repository (**simulated** workers, reviewer and GitHub); unreachable
  providers and unusable answers are told apart from errors of a worker.
- Not merged: the job dashboard (#306), because reading the state file can disturb a running production on Windows; part 2 of `T-PRD-004`, which connects the new packages.
- 4603 tests in 77 files without a failure (6 skipped), 608 s, among them 21 end-to-end tests with real ffmpeg. Evidence: `E-OVN-UNIT-2026-12-25`.
- No milestone changed its state, so recorded progress stays at 67.1 % and 26.4 %. Tests use generated media and made-up data; research and trends were also tried with a few live requests on neutral topics. Nothing is VERIFIED.

## 2026-12-24 — continuation mission: the pipeline is on `main` (`T-PRD-001` and lanes)

- `production` (#285, #286): one command from a folder of footage to a checked long-form file and shorts, with resuming, questions to a person and a report. `quality_control` (#266). Both tested with real ffmpeg on generated media.
- `source_reading` (#278): opens sources, takes exact quotes, shows differences. `outline` (#283, #287): what a recording should cover. `creator_preferences` (#279): settings learned from feedback. `short_form` (#280): estimates where the subject is.
- `editor` (#274): short caption fragments are joined. `transcription_engines` (#275): protocol for an engine of another project (J.A.R.V.I.S.), with Whisper as the fallback.
- `dev_supervisor orchestrate` (#281, `T-DEV-079`): several workers go through the whole task cycle (selection, worktree, worker, tests, review, merge, close) with bounded retries,
  recorded fallback and recovery after a crash. Shown in a disposable repository with scripted workers and reviewers; not with a live provider, real pull requests or CI.
- Orbit (#277, #282, #284): says where its progress figure comes from, and shows the Supervisor's worker cycle as live, stale, simulated or missing.
- Every change was reviewed by an agent that did not write it. The reviews found and fixed, among others, lines of the creator that vanished without a word.
- On `main` at `1b98ef1`: 4370 tests in 70 files without a failure (5 skipped), among them 9 end-to-end tests with real ffmpeg. Evidence: `E-PRD-UNIT-2026-12-24`, `E-PRD-E2E-2026-12-24`.
  #286 and #287 were merged after that run; they passed their own tests and CI.
- Recorded progress 58.5 % -> 67.1 %, because M-LFE-01, M-LFE-02, M-CRD-02 and M-HRD-01 are now IN_PROGRESS, which the present rule counts as one half each. An independent review with
  a finer scale gives 55.7 % (`coordination/mission-2026-12-24b/PROGRESS_REVIEW.md`). No weight was changed.
- Synthetic media only. Nothing was run on real footage or in a live Resolve, and nothing is VERIFIED. M-LFE-03 stays NOT_STARTED.

## 2026-12-24 — overnight mission: packages for a first pipeline from footage to a checked video (`T-PRD-002` and lanes)

- On `main`: `edit_plan` 0.2 (`T-EDT-001`), `editor` (`T-EDT-003`), `local_render` (`T-REN-001`), `timeline_assembly` (`T-ASM-001`), `short_form` (`T-SFE-001`), `transcription_engines` (`T-TRN-001`), `research_providers` (`T-RSR-002`), `asset_sources` (`T-AST-005`).
- At the end of that mission not on `main` yet: `quality_control` (`T-QC-001`, #266, changes requested) and `production` (`T-PRD-001`, branch `task/t-prd-001-production-pipeline`), the command that runs all stages. Its guide is on that branch.
- Tested on synthetic media only. Nothing was run on real footage or in a live Resolve, and nothing is VERIFIED. M-LFE-03 stays NOT_STARTED.
- Every package on `main` was reviewed by an agent that did not write it; the findings and verdicts are in the pull requests.

## Unreleased — task `T-RSV-002` step `S-RSV-002-01`: offline takeover review (branch `takeover/t-rsv-002`, pending integration)

- Main took the task over on 2026-11-20 (`AGR-RSV-TAKEOVER-01`). Offline audit of `orchestrator/resolve_executor/` against the seven acceptance criteria (table in the package README); no Resolve call, no live suite, no footage.
- Fixed, each with a test: an unfinished mutation without an `idempotency_key` did not block resubmission (now blocked under `op:<op_id>`); an unexpected exception while applying left the journal open without a result (now `UNCERTAIN`/`internal`; in preflight `REFUSED`/`internal`); `VerifyExport` failed open without output roots (now fails closed); unsupported or foreign requests were reported as validation errors (the capability gate now runs first); reserved Windows file names, trailing dots and dangling symlinks at the render target are refused; `probe.ffprobe`/`count_frames` take an injected `runner`.
- Capability inventory now uses IMPLEMENTED, NOT_TESTED and UNSUPPORTED entries beyond the VERIFIED ones; a test keeps the README table equal to the code and requires every VERIFIED entry's evidence id to exist in `PROJECT_STATUS.json`.
- 95/100: exact arithmetic shows two candidates among supported rates (99 frames, 25 fps source in a 24 fps timeline; or 100 frames in 23.976 fps); the historical case matches the first, and its `endFrame` is INFERRED, not observed. A read-only live re-inspection that would close it is listed in the README. No constant was added.
- `test_resolve_executor.py`: 85 -> 112 tests (offline). M-RSV-02 stays implemented / verification IN_PROGRESS, not VERIFIED.

## 2026-11-18 — `T-GOV-008`: autonomous PR integration policy (issue #44)

- Rule changed (Lukas's direct authorization): the Repository Coordinator (Main) may merge its own pull requests and worker pull requests when every gate of protocol section 18 passes, now including scope against the registered task, an independent reviewer worker's review bound to the diff hash, and a serialized merge with read-back. Why: full development autonomy without a human or ChatGPT in the routine merge loop. GitHub branch protection is unchanged (pull request required, `validate` required and strict, administrators enforced, no force-push, no deletion). Reserved actions stay with Lukas.

## 2026-11-18 — wave `w07-autonomous-integration`: Autonomous integration: merge gate with lock, independent review packets and validation (issue #44) (2 lanes, one pull request)

- `T-DEV-021` lane L1 (claude:repository-coordinator): T-DEV-021: dev_supervisor.integrate autonomous merge gate with seven gates, serialization lock, match-head-commit merge and read-back (86 offline tests).
- `T-DEV-022` lane L2 (claude:repository-coordinator): dev_supervisor.review: review packets and dev-review v1 marker validation (CURRENT_APPROVED/STALE/CHANGES_REQUESTED/MISSING/INVALID) for autonomous integration (T-DEV-022).
- Reviewed wave head `b0d346d9eb662d7a6602cb32af08a13bc58b4742`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-18 — wave `w06-acceptance-text-workers`: Autonomy acceptance harness, OmniRoute text-only workers, Orbit polish (issue #44) (3 lanes, one pull request)

- `T-DEV-018` lane L1 (claude:repository-coordinator): Add dev_supervisor.acceptance: isolated 13-step end-to-end autonomy acceptance harness (mocked and one bounded real haiku worker mode) with 40 offline tests (T-DEV-018, #70).
- `T-DEV-019` lane L2 (claude:repository-coordinator): Added dev_supervisor.text_worker: bounded text-only OmniRoute worker with free-route fallback and deterministic checkers (T-DEV-019).
- `T-DEV-020` lane L3 (claude:dev-orbit): Orbit: operation sections get readable row styling, and account-usage resets more than 24 h away show the date (T-DEV-020).
- Reviewed wave head `f79e9011ad4ffa2e28f279bef0e495ea6424530a`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-18 — wave `w05-orbit-operation`: Orbit operation picture, per-worker context, supervisor health/handoff, and state repair (issue #44) (3 lanes, one pull request)

- `T-DEV-015` lane L1 (claude:repository-coordinator): Orbit snapshot: operation picture (next items, idle reason), per-worker context pressure, supervisor health, handoff state and a full read-only dev_supervisor.snapshot entry point (T-DEV-015, lane w05/L1).
- `T-DEV-016` lane L2 (claude:dev-orbit): Orbit shows operation, supervisor health, handoff and per-worker context pressure; registered-only workers are never shown active and blocked tasks never as running (T-DEV-016).
- `T-DEV-017` lane L3 (claude:repository-coordinator): Supervisor state repair tool (dev_supervisor.repair) retires stale authoritative Main records safely, dry run by default (T-DEV-017).
- Reviewed wave head `4c0039fa78f35192bbc23eb784f6fb154ad9c64c`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-18 — wave `w04-autonomy-loop`: Autonomy loop for Main (task selection, wake-up, Stop hook) and Orbit readability (issue #44) (2 lanes, one pull request)

- `T-DEV-013` lane L1 (claude:repository-coordinator): Added the autonomy loop for Main: dev_supervisor.autonomy next/wait/stop-hook/main-settings (T-DEV-013, issue #63).
- `T-DEV-014` lane L2 (claude:dev-orbit): Orbit shows 5-hour and 7-day usage windows in plain language with reset times, a provenance line and a live/cached/stale/estimated/unavailable badge on every value.
- Reviewed wave head `7c3fce9fc2a8cbc212a63c0bdf045cda4240b104`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-18 — wave `w03-dev-supervisor`: Autonomous Claude development supervisor (issue #44): telemetry, lifecycle, handoff, routing, Resolve discovery, GitHub log, Orbit, CLI, docs (9 lanes, one pull request)

- `T-DEV-001` lane L1 (claude:dev-telemetry): T-DEV-001: dev_supervisor telemetry and evidence model (session files, context pressure, usage provider interface, snapshot); 90 offline tests.
- `T-DEV-002` lane L2 (claude:dev-lifecycle): w03 L2 (T-DEV-002): dev supervisor crash-safe state store, persistent worker registry and lifecycle (assign/spawn/monitor/restart/stop/collect/recover) with a fake-launcher test suite (88 offline tests); real claude launch NOT TESTED.
- `T-DEV-003` lane L3 (claude:dev-handoff): w03 L3 (T-DEV-003): verified-handoff gate (write + read-back verify with hash and ref checks), compaction policy on L1 thresholds, and safe session replacement with bounded retries and rollback; 66 offline tests.
- `T-DEV-004` lane L4 (claude:dev-routing): w03 L4: dev supervisor routing scheduler and OmniRoute client/benchmark harness with 70 offline tests; live benchmark OBSERVED (2 of 7 Gemini/Groq routes fully answered).
- `T-DEV-005` lane L5 (claude:dev-resolve-bootstrap): w03 L5 (T-DEV-005): read-only Resolve discovery module with identity MATCH/MISMATCH/UNCONFIGURED/UNAVAILABLE, 60 offline tests, and bootstrap findings (OBSERVED vs INFERRED); implemented and tested offline, live identity not VERIFIED.
- `T-DEV-006` lane L6 (claude:dev-github-log): T-DEV-006: dev_supervisor.github_log - scrubbed, refusal-safe, spool-backed idempotent GitHub progress log with gh runner; 98 offline tests.
- `T-DEV-007` lane L7 (claude:dev-orbit): Orbit: read-only supervisor snapshot (dev_supervisor/snapshot.py) and an Orbit tab in the desktop dashboard showing live/cached/stale/offline state with value ages; account usage only when OBSERVED; synthetic-fixture tests.
- `T-DEV-008` lane L8 (claude:dev-cli): w03 L8: dev_supervisor CLI (start/status/workers/assign/handoff/compact-check/replace/report/snapshot/route/doctor/config) integrating L1-L7, interactive Main launcher (new console, appended prompt file, replacement via L3), machine-local config with placeholder template; 43 offline tests; L2 headless worker path OBSERVED live once (haiku, exit 0, result OK).
- `T-DEV-009` lane L9 (claude:dev-docs): w03 L9: added DEVELOPMENT_OPERATING_SYSTEM.md (reusable development operating system guide with capability status table), scoped AGENTS.md/WORKFLOW.md and updated ENVIRONMENT.md, added test_dev_docs.py.
- Reviewed wave head `b9564e03115d569135017e05479598085f1e4639`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-17 — wave `w02-openverse-live-fixes`: Openverse adapter fixes from the live verification run; record the evidence (1 lanes, one pull request)

- `T-AST-004` lane L1 (claude:asset-recovery): T-AST-004 (wave w02, lane L1): Openverse licence-text URL derived canonically (response license_url ignored), distinct retryable RATE_LIMITED code for HTTP 429, and the 2026-11-17 live-run evidence recorded in ASSETS.md (REPORTED, narrowly scoped); new tests; M-AST-02 stays in progress.
- Reviewed wave head `ab37de4ab0e0bb6543ef4d7b0a542a82828d1bb4`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## Unreleased — task `T-RSV-002` claim (branch `task/t-rsv-002`, pending integration)

- Claim only: registers `T-RSV-002` (owner `claude:resolve-stream`, 24-hour lease, exclusive resource `resolve`) for the safe Resolve execution layer (`M-RSV-02`), a new package owner entry `resolve_executor` (assigned directly by Lukas), `AGR-GOV-REGISTRY-01` extended to it, and steps `S-RSV-002-00` (claim, `READY_FOR_REVIEW`) and `S-RSV-002-01` (implementation, `PLANNED`). No source, test, documentation, status or milestone change. `SESSION_HANDOFF.md` regenerated with the official command.

## Unreleased — task `T-RSR-001` Research security remediation, Assignment 6 (step 01 `READY_FOR_REVIEW`, pending review)

- Findings F-01, F-02, F-04, F-05, F-06, F-07 of the Assignment 5 audit (NOT READY). The audit record establishes no F-03 and none is invented. Each attack was reproduced against `origin/main 0129423` first; see the pull request for the matrix.
- `orchestrator/research/`: attestations bind `bind_context(brief id, topic kind)`; source subject signs `text_origin`; `RemoteVerifier`, `TrustPolicy(require_separated_verifier, require_ledger_seal)` and `check_signing_request`; retrieval needs a trusted gatherer and unretrieved leads are capped at 0.25; append-only evidence ledger with human resolutions and an optional orchestrator seal; bounded origin bonus and contested-fact caps in scoring; stored relevance and `text_origin` are validated, exports and Markdown recompute. New `ledger.py` and `README.md`. Schema `research-brief/0.5`; old attestations no longer verify (signer-contract change); `research->creative_director/0.3` unchanged.
- `orchestrator/tests/test_research.py`: 284 -> 354 tests (adversarial regression tests per finding plus interactions). Deployment-level F-02 is NOT complete: it needs an orchestrator-side verification service and a policy-enforcing signer. Synthetic data only; nothing VERIFIED.

## Unreleased — task `T-RSR-001` claim (branch `task/t-rsr-001-claim`, pending integration)

- Claim only: registers `T-RSR-001` (owner `claude:research-stream`, 24-hour lease, `AGR-GOV-REGISTRY-01` extended to it) and steps `S-RSR-001-00` (claim, `READY_FOR_REVIEW`) and `S-RSR-001-01` (implementation, `PLANNED`, not started). Owned paths: `orchestrator/research/`, `orchestrator/tests/test_research.py` and the four shared registry files. No source, test, documentation, status or milestone change.
- Scope: findings F-01, F-02, F-04, F-05, F-06, F-07 recovered from the Assignment 5 audit (NOT READY). The audit report is not in the repository and no F-03 finding is established by the available evidence. `SESSION_HANDOFF.md` regenerated with the official command.

## 2026-11-17 — task `T-GOV-007` wave w01 outcome recorded (complete)

- `PROJECT_STATUS.json`: `M-AST-02` moves from NOT_STARTED to IN_PROGRESS (implementation and verification, unit level) on evidence `E-AST-ACQ-0001`; it is not implemented or verified and the remaining work is named in the milestone. The deferred Research (M-RSR-02) and Creator DNA review (M-DNA-03) work is listed in `next_actions`. `computed` refreshed with `governance score --write`. Record-only: no source, test or documentation change.

## 2026-11-17 — wave `w01-acquisition-providers-review`: Offline-first asset acquisition (lane L1); research providers and creator review deferred (1 lanes, one pull request)

- `T-AST-003` lane L1 (claude:asset-recovery): T-AST-003 (wave w01, lane L1): Asset acquisition pipeline, offline and transport-injected: bounded fetch, quarantined library records, licence-text evidence with drift detection, LocalFolderProvider (strict sidecar schema) and Openverse request builder/parser (NOT TESTED live); 135 new unit tests; nothing is VERIFIED.
- Reviewed wave head `da3f4ddc319e6c53378e09754cf9283b24bce0bc`. Records generated by `governance wave close`; approval recorded as REPORTED (it does not claim Lukas reviewed the code).

## 2026-11-17 — task `T-GOV-006` wave tooling fixes found while closing wave w01 (complete)

- `wave verify` now measures a wave against the merge-base with `origin/main`, so files that came in when main was merged into the wave branch are not reported as stray (a real stray file is still caught; git test added). The `validate` workflow now accepts the closeout commit on every push to a `wave/**` branch: before this, the push-event run failed after `wave close` and, because it shares the required check name `validate`, blocked the wave pull request. `WAVE_PROTOCOL.md` step 9 documents merging main into the wave branch first.

## 2026-11-17 — task `T-DSH-002` dashboard dark mode (complete; release 1.1.0 follows the merge)

- Desktop dashboard 1.1.0 adds **Light / Dark / System** appearance. System is the default and follows Windows live; the choice is saved in its own file (`theme.json`) and applied to Electron's `nativeTheme` before the window is created, so the first paint is already themed. Presentation only: `model.js`, `sync.js`, `github.js` and `controller.js` are unchanged and a test asserts they never mention the theme.
- The dark palette is designed separately (blue-slate surfaces, softened status colours, glowing travelled road), not inverted; the light palette was retuned where status text on tinted pills was below 4.5:1. Every colour in the stylesheet is a token (a test fails on any hard-coded colour). Both themes are measured by tests (contrast of 40 pairings, status colour distinctness, glyphs not colour alone) and by the packaged app's self-test, which audits the contrast of every rendered text element on overview, global roadmap, an agent roadmap and the gate in all three modes.
- Tests: 18 new Node tests (79 in total), self-test checks added after the existing ones (existing checks unchanged). Windows notifications, tooltips and scrollbars follow Windows; the app has no dialogs of its own. macOS and Linux NOT TESTED.

## Unreleased — task `T-CRD-001` implementation (branch `task/t-crd-001-impl`, `COMPLETED`, ChatGPT-approved; PR #27 merge pending)

- `S-CRD-001-01` in one batch: `ResearchContext.from_packet()` accepts only `research->creative_director/0.3` (missing, non-string, malformed, older or newer versions make the whole packet unusable, with a high-severity issue); `ResearchItem` preserves the original claim kind/status, `safety_critical`, `unresolved_safety_warning` and the producer `usage` as typed metadata, separate from the derived usage; missing or malformed safety metadata, an unresolved warning, an unverified safety-critical claim or a producer-usage mismatch restrict the claim (capped below verified, usage `unresolved_safety_do_not_recommend`); a verified safety-critical claim may stay verified but can never be a hook; verified facts require complete supporting provenance (recognized review label and verification level), with missing metadata failing closed.
- New deterministic `StoryBrief.research_digest` (integrity consistency check, not authentication); the validator recomputes it and re-derives every derived research field, and rejects tampering and hooks that rely on unresolved, safety-critical, warned or metadata-less claims. Schema versions bumped: story brief and editor view `0.2` -> `0.3` (documents under 0.2 must be re-planned; no consumer outside the package).
- Review rework: duplicate entries for one claim id are judged on their own metadata, selected by a total order (not input position) and merged pessimistically; any disagreement on producer kind, status, usage or safety flags is recorded in `metadata_conflicts` and restricts the claim. The research digest also covers text, attribution and source ids and is carried and validated by the editor view. `origin/main` (18e970e) merged in without rebase or force-push; the step was set back to `IN_PROGRESS` at the merge checkpoint and returned to `READY_FOR_REVIEW`.
- Tests: `test_creative_director.py` 132 -> 189 (synthetic only; existing fixtures migrated to the 0.3 packet shape). Full suite 1366 tests, 1 skipped, OK (reported by Claude on the pre-integrator-fix implementation head). Docs: new `orchestrator/creative_director/README.md`. The producer usage rule is mirrored by value and pinned only by explicit cases in this package (documented manual synchronization risk). No change to the Research producer, Asset package, Creator DNA or cross-package tests. Step 00 recorded `COMPLETED` (PR #18, merge commit `9dfaec2`).
- Integrator correction under `AGR-CRD-TRACKER-HISTORY-01`: `dashboard/tracker_check.py` now checks every committed tracker snapshot on the task branch's first-parent history, including merge commits, before checking the working tree. The transition graph is unchanged; no waiver is used. `DEVELOPMENT_STEP_PROTOCOL.md` documents the behavior, `test_development_tracker.py` covers legal intermediate transitions, hidden illegal transitions, newer-main merges, already-validated main-side transitions and GitHub's synthetic PR merge checkout, and `.github/workflows/validate.yml` passes the actual PR head ref.

## 2026-11-17 — task `T-DSH-001` Creator Studio desktop development dashboard (complete; release follows the merge)

- New Windows desktop application `dashboard/desktop/` (Electron; portable `.exe` published as GitHub Release `dashboard-v1.0.0` after this merges). Read-only, no login or token: on open and on Refresh it reads the public repository at one commit of `main` (`PROJECT_STATUS.json`, `ACTIVE_TASKS.json`, `DEVELOPMENT_TRACKER.json`, `AGENT_REGISTRY.json`, the filming checklist, and `wave/*` and `lane/*` branches), shows the last sync time and source commit, warns when offline or stale and keeps a usable last-known snapshot.
- Screens: overview (canonical global progress copied from `PROJECT_STATUS.json`, never recalculated; clickable metric opens the global roadmap), one tab per active agent with a winding road, milestone checklists, evidence and GitHub links, current assignment and next task, the global roadmap in dependency order, and the `G-FIRST-REAL-VIDEO` gate (pending until the canonical trigger fires, then a banner, taskbar flash and one notification, with `FIRST_REAL_VIDEO_CHECKLIST.md`). Existing `dashboard/index.html` and `build_snapshot.py` are unchanged.
- New canonical file `AGENT_REGISTRY.json` (who is responsible for which milestones and streams; no progress data) with `orchestrator/governance/agents.py`, checked by `governance validate`. Adding an `active` agent gives it a tab with no code change. Wave lanes may carry an optional `milestones` list; generated lane briefs ask lanes to push their branch regularly so the dashboard can see them working.
- Tests: 61 Node tests (GitHub parsing, missing/malformed/stale/offline data, dynamic tabs, gate before and after its trigger, no credentials in the source), 17 registry tests and 7 cross-language tests proving the app's credits, phase figures, agent assignment and gate state equal `governance.status` on the current records. The packaged exe was run end to end with `--selftest` (live GitHub, offline from the saved copy, and local fixture). `validate.yml` now runs the Node tests. Windows only; unsigned; Linux and macOS NOT TESTED.

## 2026-11-17 — task `T-GOV-005` wave wording follow-up (complete)

- `CLAUDE.md`: a wave lane's manifest entry is its claim and it never edits `ACTIVE_TASKS.json`; standalone tasks still claim first; a redundant sentence added by T-GOV-004 is removed; no step stops inside a wave.
- `PROJECT_STATUS.json`: evidence `E-OBS-PROTECTION-0001` records the branch protection configured on `main` after T-GOV-004 merged (read back with `gh api`: `validate` required and up to date, administrators included, pull request required, no force-push or deletion). Documentation and records only; no product package changes.

## 2026-11-17 — task `T-GOV-004` parallel wave infrastructure (complete; lease and owned paths released)

- Infrastructure only; no product subsystem and no Creative Director file is touched. Claim, implementation and closeout share one pull request (PR #28) under the one-time bootstrap exception; Lukas directed the Repository Coordinator to integrate it, recorded as `approved_by: lukas` with a `DIRECT` source that does not claim a code review. The tracker's review step was folded into this pull request.
- New `governance wave` commands (`orchestrator/governance/waves.py`): `validate`, `init`, `worktrees`, `submit`, `status`, `verify`, `close`. A wave is an integration branch `wave/<id>` with a manifest of lanes that own disjoint paths; lanes work in their own worktrees, deliver themselves with a fast-forward push (the lock), and `close` writes the registry, tracker, changelog and handoff records once, so a whole wave reaches `main` in one pull request without claim, step-start, lease-renewal or closeout pull requests.
- `.github/workflows/validate.yml` (status check on pull requests and `wave/**` pushes) and `.githooks/pre-push` (safety net for `main`, `wave/` and `lane/` refs). VERIFIED 2026-11-17: branch protection and rulesets are not available on this plan (HTTP 403); Actions is enabled. The workflow cannot block a merge.
- `WAVE_PROTOCOL.md`, `waves/` (template and README), `PROJECT_OPERATING_PROTOCOL.md` section 17, `DEVELOPMENT_STEP_PROTOCOL.md` section 6a and a `CLAUDE.md` rule. `tasks.py` accepts `lane/<wave>/<lane>` branch names. `.gitattributes` keeps hooks LF.
- 2026-11-17 reconcile (Lukas's direct instruction): the repository is now **public**, so branch protection is available; the documents say so (`ENVIRONMENT.md`, protocol section 7, `PROJECT_STATUS.json` open decision, milestone M-INF-01 and evidence `E-OBS-REMOTE-0002`) and protection on `main` (pull request required, `validate` required and up to date, administrators included, no force-push or deletion) is configured by the Repository Coordinator right after this merges. A history scan found no credentials or media.
- Waves are the normal path for substantial work. New `PROJECT_OPERATING_PROTOCOL.md` section 18 defines the Repository Coordinator (autonomous integrator for waves and routine pull requests: gates, exclusions, records). `wave close` takes `--approver chatgpt|repository_coordinator|lukas`; the tracker completion gate accepts `approved_by` and rejects a record that claims a ChatGPT review that did not happen.
- `orchestrator/tests/test_waves.py`: manifest, scope, generated-record, git-flow and CLI-wiring tests (real bare origin, concurrent push, scope tampering) and the hook; the `validate` workflow ran green on its pull request (VERIFIED 2026-11-17). Implemented, not VERIFIED on a real wave: no real wave has run yet.

## Unreleased — task `T-CRD-001` claim (branch `task/t-crd-001-claim`, pending review)

- Claim only: registers `T-CRD-001` (owner `claude:creative-director-stream`, 24-hour lease, references `AGR-GOV-REGISTRY-01`) and its steps `S-CRD-001-00` (claim, `READY_FOR_REVIEW`) and `S-CRD-001-01` (implementation, `PLANNED`, not started). Owned paths: `orchestrator/creative_director/` (includes the new `README.md`), `orchestrator/tests/test_creative_director.py` and the four shared registry files. No source, test, documentation, status or milestone change.
- Refreshed 2026-11-17: `origin/main` merged into the branch (no force-push) to resolve conflicts after PR #18's base went stale; the lease was renewed for 24 hours. Task definition, owned paths and scope unchanged; still claim only.
- Planned fix, not yet made: `ResearchContext.from_packet()` accepts any `research->creative_director/` prefix and ignores `safety_critical`, `unresolved_safety_warning` and producer `usage`; Step 1 requires exactly `research->creative_director/0.3`, preserves the original claim status and safety metadata, fails closed on missing or malformed safety metadata, caps unresolved safety claims below verified, forbids safety-critical claims as hooks and adds a research digest (integrity consistency check, not authentication). `SESSION_HANDOFF.md` regenerated with the official command.

## 2026-11-17 — task `T-AST-002` closeout (complete; lease and owned paths released)

- `T-AST-002` is complete. Step-start PR #24 (merge commit `8c0b5c5939aaf298734a7fd8029ebe6b57285194`) and implementation PR #25 (merge commit `b462219e45f54b97d4264825cdf9276f77be5c63`; reviewed head `9a48c9faef83f38a8089a380d595f2b0dbb85f88`) were technically approved by ChatGPT under Lukas's standing delegation and merged, after takeover claim PR #22 and Step 0 closeout PR #23. This closeout moves `S-AST-002-01` to `COMPLETED` with a `REPORTED` completion record (this does not claim Lukas personally reviewed the code), sets `T-AST-002` `COMPLETED` and clears its lease and owned paths. `SESSION_HANDOFF.md` regenerated with the official command.
- Scope of the work: `evaluate_rights` now quarantines a non-empty `required_uses` against an empty `allowed_uses` with the new reason code `USE_NOT_DECLARED`; three synthetic regression tests. Implemented on synthetic data only; not VERIFIED on real asset records. `PROJECT_STATUS.json` is unchanged. `T-AST-001` stays `RELEASED`; open PR #17 and the abandoned branch/worktree were left untouched for the integrator to dispose of.

## Unreleased — task `T-AST-002` Step 1 (branch `task/asset-required-uses-fail-closed-recovery`, `READY_FOR_REVIEW`, pending review)

- `evaluate_rights` in `orchestrator/assets/rights.py` now fails closed: a non-empty `UseContext.required_uses` against an empty `allowed_uses` quarantines with the new reason code `USE_NOT_DECLARED` instead of passing silently (found in the Asset Agent rights audit of 2026-11-13). Explicitly allowed uses still pass and a required use missing from a non-empty `allowed_uses` still quarantines as `USE_NOT_ALLOWED`. No other rights-policy change.
- Three synthetic regression tests added to `orchestrator/tests/test_assets.py`. Continues the abandoned `T-AST-001` work by re-applying its `rights.py`/test diff (from `cc98875`); PR #17 and that branch/worktree are untouched. Implemented and tested on synthetic data only; not VERIFIED on real asset records. `PROJECT_STATUS.json` is unchanged. `SESSION_HANDOFF.md` regenerated with the official command.

## Unreleased — task `T-AST-002` Step 0 closeout (branch `task/t-ast-002-step0-closeout`, pending review)

- Administrative only: takeover claim PR #22 was technically approved by ChatGPT (delegated integrator under Lukas's standing instruction; this does not claim Lukas personally reviewed the code) and merged into `main` (merge commit `db2fb3554ede9655b79aa4f7ad6233a0651805c5`; reviewed head `7c2d35f8ff42d04682a51b427c449689f8cd22ad`). `S-AST-002-00` moves to `COMPLETED` with a `REPORTED` completion record dated 2026-11-17. `T-AST-002` stays `ACTIVE`; `S-AST-002-01` stays `PLANNED` and is not started. `T-AST-001` history, PR #17 and the abandoned branch/worktree are untouched. `SESSION_HANDOFF.md` regenerated with the official command.

## Unreleased — task `T-AST-002` takeover claim (branch `task/asset-required-uses-fail-closed-recovery`, pending review)

- Claim only: Lukas confirmed on 2026-11-17 that `claude:asset-stream` is abandoned (lease expired 2026-11-15). `T-AST-001` is marked `RELEASED` with its lease cleared; the original branch `task/asset-required-uses-fail-closed` (head `cc98875`, PR #17) and its worktree are preserved untouched. `T-AST-002` (owner `claude:asset-recovery`, 24-hour lease, depends on `T-AST-001`) and steps `S-AST-002-00` (claim, `READY_FOR_REVIEW`) and `S-AST-002-01` (implementation, `PLANNED`, not started) are registered; `package_owners.assets` and `AGR-GOV-REGISTRY-01` now name the new owner/task. All `T-AST-001` tracker steps are preserved as history. No source, test, status or milestone change.
- `SESSION_HANDOFF.md` regenerated with the official command.

## 2026-11-17 — task `T-DNA-001` closeout (complete; lease and owned paths released)

- T-DNA-001 is complete. PR #20 was reviewed by ChatGPT and merged into `main` (merge commit `59b14a6c0215fbeb22321fc790750a4926e3bd19`; reviewed head `30ab9b39fe43c428110c699e577492d574a1d1ca`) after claim PR #15 and step-start PR #19. This closeout pull request moves S-DNA-001-01 to `COMPLETED` with a `REPORTED` completion record (ChatGPT technically approved the step and merged under Lukas's standing delegation; this does not claim Lukas reviewed the code), sets T-DNA-001 `COMPLETED` and releases its lease and owned paths. `SESSION_HANDOFF.md` regenerated with the official command.
- Scope of the work (recorded in PR #20): schema v4 Creator DNA revocation and restore model, regression tests and `CREATOR_DNA.md`. Implemented on synthetic data only; not VERIFIED on real data. `PROJECT_STATUS.json` is unchanged.
- The lease had expired on 2026-11-15 before this closeout; no other session took over the paths.

## Unreleased — extend AGR-GOV-REGISTRY-01 to T-CRD-001 (integrator change)

- Extends the shared-registry integration agreement to include T-CRD-001. The four covered paths and per-task record ownership rules are unchanged; the Creative Director claim must still be registered in its own claim pull request before implementation.

## Unreleased — task `T-DNA-001` safe evidence revocation and restoration (branch `task/t-dna-001-claim`, `READY_FOR_REVIEW`)

- Claim PR #15 merged (merge commit `e164f5ca28b5d5de063edfe8a29685699131b5f8`, reviewed head `c559117e46a62b545d9994d6b8e417b6050e7464`); `S-DNA-001-00` `COMPLETED` (REPORTED approval), `S-DNA-001-01` now `READY_FOR_REVIEW`.
- `creator_dna` (schema v4): creator rejection and attribution revocation are independent state on an evidence item; `rejected` is a read-only property true for either. Revocation is its own `attribution_revoked` event (decision ID and reason); `evidence_review` accepts only `reject` and `restore`.
- Fixed: `restore_evidence()` could make revoked evidence count again (also on replay), and revoking evidence the creator had already rejected was not recorded. Restore now clears only the creator's rejection and is refused for revoked evidence; revocation is recorded for creator-rejected evidence and is idempotent per decision.
- Legacy v1 to v3 logs replay with their original semantics. A pre-v4 `reject` whose note starts `attribution revoked (` only sets read-only warning flags (`legacy_possible_revocation`, `legacy_restored_after_possible_revocation`, `DNAStore.legacy_warnings()`, export key `legacy_evidence_warnings`); new restores on flagged items are refused. An unknown `evidence_review` action now fails replay instead of being read as a restore.
- 17 synthetic regression tests in `test_creator_dna.py`; `CREATOR_DNA.md` documents the model. `speaker_attribution/` and cross-package tests are untouched (`test_speaker_attribution.py` run unmodified: pass). `SESSION_HANDOFF.md` regenerated with the official command.

## Unreleased — task `T-AST-001` start and registry agreement (branch `task/asset-required-uses-start`, pending review)

- Governance-only: records claim PR #13 merged (merge commit `12c5964781261fcc49ce6e62030636aad4b64fce`) with `S-AST-001-00` `COMPLETED`, and sets `S-AST-001-01` `IN_PROGRESS`. No Asset code or tests.
- Adds integration agreement `AGR-GOV-REGISTRY-01` (T-AST-001 and T-DNA-001 may each edit only their own records in `ACTIVE_TASKS.json`, `DEVELOPMENT_TRACKER.json`, `CHANGELOG.md`, `SESSION_HANDOFF.md`; changelog append-only; handoff regenerated; merges serialized by ChatGPT) and lists it on T-AST-001 only. T-DNA-001's entry is not edited here.

## Unreleased — task `T-AST-001` claim (branch `task/asset-required-uses-fail-closed`, pending review)

- Claim only: registers `T-AST-001` (owner `claude:asset-stream`, 24-hour lease, restarted 2026-11-14 when the branch was refreshed with `origin/main` adc0f99) and its steps `S-AST-001-00` (claim, `READY_FOR_REVIEW`) and `S-AST-001-01` (implementation, `PLANNED`, not started). No source, test, status or milestone change.
- Planned fix, not yet made: `evaluate_rights` currently passes a required use silently when a record's `allowed_uses` is empty; Step 1 will quarantine that case. `SESSION_HANDOFF.md` regenerated with the official command.

## 2026-11-14 — T-GOV-003 Per-task development step limit (complete; lease and owned paths released)

- T-GOV-003 is complete. PR #11 was reviewed by ChatGPT and merged into `main` (merge commit `232172e62f3f7c7d1ba04d5a438d03689b9483d2`; reviewed head `e4dd01cd62c3e382e5fc79bffd1387402323b677`). Final closeout PR #12 moves S-GOV-003-01 to `COMPLETED` with a `REPORTED` completion record (ChatGPT reviewed and merged under Lukas's standing delegation; this does not claim Lukas reviewed the code), sets T-GOV-003 to `COMPLETED`, and releases its lease and owned paths.
- PR #10 reviewed by ChatGPT and merged into `main` (merge commit `cd6412bc4d207adc238b4f400c33870e2f3b1b9f`; reviewed head `c05fb31bd19c6fd97463407edfd397857285e4d2`). S-GOV-003-01 is now `READY_FOR_REVIEW`; a final closeout PR will record this PR's merge, complete the step and release the lease and owned paths.

- PR #9 merged by ChatGPT as delegated integrator (merge commit `67b70dc251a4708957f1952d6032b3a4e1735043`, reviewed head `c9b1a6010e894fe181cbd77060d4291913249250`). Pull request #10 records the merge evidence and completes S-GOV-003-00 with a REPORTED completion record. T-GOV-003 stays `ACTIVE` with its lease and owned paths and S-GOV-003-01 is now `READY_FOR_REVIEW`; a final closeout pull request after PR #11 is merged will complete the step and release the lease. The bootstrap exception (claim and implementation in one pull request) applied to T-GOV-003 only.
- `dashboard/tracker_check.py`: the limit of one `IN_PROGRESS`/`READY_FOR_REVIEW` step is now counted per task, so different tasks may each have one; steps stay sequential within each task, the error names the task, unregistered tasks are still rejected.
- `DEVELOPMENT_STEP_PROTOCOL.md` (section 3 item 1, history) and `PROJECT_OPERATING_PROTOCOL.md` (section 15, history) say the limit is per task. Claims, leases, one writer to `main`, one pull request integrated at a time and stopping at `READY_FOR_REVIEW` are unchanged.
- Repaired `test_protocol_authority_rules_do_not_contradict_the_standing_instruction` and `test_active_tasks_wording_matches_protocol_section_3a`, which still expected Lukas alone to merge pull requests; they now assert the delegated-integrator wording. Added per-task tests.
- Claim and implementation share one pull request as a **one-time bootstrap exception** approved by ChatGPT as delegated integrator; later tasks need their own claim pull request.

## 2026-11-13 — T-GOV-002 Development Tracker (PR #5 merged; follow-up lease release)

- Claim merged earlier as PR #4 (merge commit `27685bac2b0bc58c961e4e3d26b57af38f1bc3b2`), including a narrow fix so `test_leases_exit_codes` uses a fixture registry.
- Added `DEVELOPMENT_TRACKER.json` (step-level record linked to task ids; holds no milestone, weight, percentage or lease data), `DEVELOPMENT_STEP_PROTOCOL.md` (one reviewed step at a time; stop at `READY_FOR_REVIEW`; ChatGPT may approve and authorize progression and handles task PR integration and lease release under Lukas's explicit standing delegation; Claude never self-approves or merges), `dashboard/tracker_check.py` (stdlib validator for structure, linkage, transitions and the completion gate) and `orchestrator/tests/test_development_tracker.py`.
- `CLAUDE.md` and `PROJECT_OPERATING_PROTOCOL.md` (new section 15) now require the step protocol. Removed the expired agreement `AGR-GOV-LEASE-TEST` from `ACTIVE_TASKS.json`.
- Review correction (same branch): `tracker_check.py` now has `--against REF`, which compares the tracker with the one committed at REF and rejects illegal transitions, edits to completed steps and removed steps; tests drive it through the real CLI with a throwaway Git repository. Previously only helper functions did this and the CLI did not call them. Without `--against` no history is checked.
- Step 02: `dashboard/build_snapshot.py` (stdlib only) writes one JSON snapshot to an explicit `--out` path from `PROJECT_STATUS.json`, `ACTIVE_TASKS.json` and `DEVELOPMENT_TRACKER.json` (read-only; refuses invalid sources). It records the source commit, branch, UTC time and working-tree cleanliness (null if git is unavailable), copies progress figures unchanged, labels itself a snapshot that is not live GitHub data, and scrubs private/local paths, media file names and credential-looking strings. Tests added to `test_development_tracker.py`. A second review found that dictionary keys were not scrubbed: keys are now scrubbed like values, and two keys that become identical afterwards are refused (exit 2) instead of silently overwritten. After ChatGPT's review the scrubber was strengthened: Windows backslash paths for private folders, POSIX absolute paths (`/mnt`, `/tmp`, `/root`, `/workspace` and similar), `file:` URLs, `../`, `~/` and `$HOME` paths are removed whole, not just their media file names, with regression tests across many source fields; ordinary repository paths and GitHub URLs are unchanged. The module documentation no longer says an unavailable Git causes exit code 2 (the snapshot is still written with null Git metadata).
- Step 04 closeout: `DEVELOPMENT_STEP_PROTOCOL.md` section 3a resolves the contradiction between "only Lukas starts the next step" and Lukas's standing instruction to ChatGPT: ChatGPT may give technical approval and authorize the next step; Claude still stops at `READY_FOR_REVIEW` and never self-approves; ChatGPT handles task PR integration and lease release under Lukas's explicit standing delegation; Lukas retains final authority. `PROJECT_OPERATING_PROTOCOL.md` (table row, section 15) and the tracker's status descriptions were aligned. The completion gate was not weakened: `completion.source` must now begin with `DIRECT` or `REPORTED` (checked by `tracker_check.py`, with tests). `CLAUDE.md` was aligned with section 3a by ChatGPT in commit `ca6d802db725d2b8457fd81a10ae57ae5641095c` (Claude's own edit to it was not permitted in the session), and the changelog wording by `93b13349300341b6aa3372a3dee69688b0139e8d`.
- Further Step 04 corrections: the `lukas_confirmed` validation message now matches section 3a (the standing instruction is an allowed confirmation recorded with a `REPORTED` source), and the T-GOV-002 description and acceptance criterion in `ACTIVE_TASKS.json` were reworded to match; the lease and ownership are unchanged.
- Dashboard check in a real browser: the page was loaded in the already-installed Chrome (headless, driven through its DevTools protocol, nothing installed) with a generated snapshot: all sections rendered at 1280 and 390 px wide with no horizontal overflow, a bad file showed an error, no page errors and no non-file network requests. Not covered: drag-and-drop, dark mode, other browsers.
- Final implementation PR #5 merged into `main` by ChatGPT under Lukas's explicit delegation (merge commit `75b68d83aab5dbab57178f95b43012c7f5051209`). Step 04 was technically approved at `23953857ddeda5a02f7c991a32d5ea0af464b0f1`; the full-suite rerun at that exact head was reported as 1,244 tests in 193.4s, OK (1 skipped), not independently run by ChatGPT. The follow-up closeout PR records completion and releases the task lease and owned paths.
- No milestone state, weight, computed progress, evidence or gate changed. Step 03 added `dashboard/index.html`, a self-contained read-only viewer for a snapshot file (file picker and drag-and-drop, no network access, no credentials, text set only via `textContent`); it shows the snapshot warning, progress copied from the snapshot, the current step with its completion gate and terminal-clear status, task steps with criteria and evidence, milestones by phase, decisions, blockers, next actions and the recorded GitHub facts. Its pure logic is tested under Node when Node is installed; it has not been opened in a real browser by Claude.

## Unreleased — branch `task/governance-housekeeping` (governance wording only, pending review)

- `PROJECT_STATUS.json`: removed `next_actions` that referred to the now-merged PR #2 and to connecting/testing the ChatGPT connector; added the REPORTED connector retrieval and an action to confirm the weekly automation's access.
- Notification wording (`PROJECT_STATUS.json` gate, `PROJECT_OPERATING_PROTOCOL.md` section 14, `ROADMAP.md`, `FIRST_REAL_VIDEO_CHECKLIST.md`) now distinguishes the repository's own reminders from the REPORTED weekly ChatGPT "Phase 6 Readiness Check": scheduled existence is not evidence of successful private-repository access, which is NOT VERIFIED.
- No milestone state, evidence, weight or gate trigger changed; `SESSION_HANDOFF.md` regenerated.

## 2026-11-09 — `93a9a829e073595151666f99b0d1a57416db28c3` Governance layer (PR #1, task `T-GOV-001`, merged)

Merged with a merge commit; PR head `4eb229645dc054939dea1b1ee4a9e6089671df42`. Full suite on merged main: 1166 tests, 0 failures, 0 errors, 1 skipped. Evidence: `E-FULLSUITE-0003` in `PROJECT_STATUS.json`.

### Added
- `PROJECT_OPERATING_PROTOCOL.md`: rules for parallel Claude Code and ChatGPT work (branches, worktrees, ownership, task leases, integration, tests, security, ChatGPT procedure).
- `PROJECT_STATUS.json`: 28 weighted milestones with separate implementation and verification records and an evidence registry.
- `ACTIVE_TASKS.json`: package ownership registry (unresolved owners recorded as `UNRESOLVED`), shared-file list, integration agreements and the task registry.
- `SESSION_HANDOFF.md`: generated from the two JSON files.
- `orchestrator/governance/` and `orchestrator/tests/test_governance.py`: validation, a deterministic progress calculation (`python -B -m governance score`), lease checks and the handoff generator.
- `AI_Creator_Studio_Documentation/ENVIRONMENT.md`: development environment and setup facts, labelled VERIFIED or REPORTED.
- `CHANGELOG.md` (this file).

### Self-review corrections (same branch, after the first push)
- Scoring: `weights_status` is now an enum (`PROPOSED` or `APPROVED`); approval needs a human, a date and a `weights_fingerprint`, so any later weight change invalidates it. `human_review` evidence must name a human and carry `real_input: true`. `score` and the handoff say whether weights are proposed and how many milestones are verified on reviewed real input.
- Tamper resistance: `governance validate --against <ref>` rejects removed milestones, edited or removed evidence, verification upgrades without new evidence, and weight changes after approval.
- Ownership: directory claims without a trailing slash and case variants now overlap; branch prefixes must match the owner type; new `governance scope` compares a branch's changed files with its claimed paths.
- User-action gate `G-FIRST-REAL-VIDEO` (tell Lukas to start producing real videos when the first long-form pipeline is ready) in `PROJECT_STATUS.json`, `PROJECT_OPERATING_PROTOCOL.md` section 14, `CLAUDE.md`, `ROADMAP.md`, the generated handoff and the new `FIRST_REAL_VIDEO_CHECKLIST.md`. Validation fails once the trigger fires while the gate is still PENDING. No external notification exists.
- Real-input evidence from the local `Projects/my-first-test` recorded as machine-local observations (ingest and shot detection of one real file, transcription experiments). No verification level was raised and nothing is VERIFIED.
- Filming gate trigger corrected on Lukas's review: it now fires on a dedicated readiness milestone `M-LFE-03` (weight 4, PROPOSED, NOT_STARTED), not on long-form assembly (`M-LFE-01`). The milestone may be marked implemented only if its dependencies are implemented and each of five readiness criteria (RC-1 to RC-5: footage processed, validated plan and Resolve timeline, complete long-form render, initial QC and export verification, originals preserved with recoverable state) has `test_run` or `observation` evidence. Readiness to begin real-world validation, not proof of production-quality editing. The generated handoff shows the criteria while PENDING and the checklist when TRIGGERED. Adding the milestone moved the figures to 35.4% implementation and 12.2% verification (29 milestones, weight 164).
- 44 new governance tests (97 in total).

### Changed
- `CLAUDE.md`: new section 0 pointing sessions at the governance files and the branch/ownership rules.
- `ROADMAP.md`: status-authority note, milestone index, Phase 0 read-only MCP item ticked on the strength of the 2026-11-08 change-log record, notes that offline Research, Asset and Creative Director foundations exist.
- `DECISIONS_AND_OPEN_QUESTIONS.md`, `MASTER.md`, `README.md`, `AGENTS.md`, `RESEARCH.md`, `ASSETS.md`: small status corrections and pointers; no design decision changed.

## 2026-11-09 — `5f6925e` Treat machine-local files as optional in test_claude_md; validate .mcp.json.example

- A fresh clone failed `test_referenced_files_exist` because `CLAUDE.md` names `pro.ps1`, `backup.ps1`, `.mcp.json` and `tools/`, which are git-ignored. They are now optional (existence only, never read).
- New tests: the optional files must be git-ignored and still mentioned; `.mcp.json.example` must be valid, placeholder-only and free of personal paths.
- Full suite: 1069 tests, 0 failures, 0 errors, 1 skipped (symlink test), on the original project and on a clean clone.

## 2026-11-09 — `51fcd85` Initial import of CreatorStudio source and documentation

- 108 files: `orchestrator/` (creator_state, media_analysis, creator_dna, speaker_attribution, creative_director, research, assets, tests), `AI_Creator_Studio_Documentation/`, `CLAUDE.md`, `TOOLS.md`, `.claudeignore`, `.gitignore`, `.gitattributes`, `.mcp.json.example`, `Incoming/README.md`.
- Excluded on purpose: footage and derived per-project data, `tools/`, launchers, `.mcp.json`, local settings, media and model files.
- One change to existing source before import: the `FAKE_TOKEN` fixture in `orchestrator/tests/test_state.py` was replaced with a fully synthetic value (it had shared a prefix with a real credential).
- Pre-import baseline: 1067 tests, 0 failures, 0 errors, 1 skipped.

