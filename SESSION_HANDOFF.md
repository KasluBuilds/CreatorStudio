<!-- GENERATED FILE. Do not edit by hand. Regenerate with:
     cd orchestrator && python -B -m governance handoff --write
     Source of truth: PROJECT_STATUS.json and ACTIVE_TASKS.json. -->

# Session handoff

Status record dated **2026-12-24**. Baseline commit **`93a9a829e073`** on `main`.

## User-action gates (things Lukas must be told at a milestone)

- **G-FIRST-REAL-VIDEO - Stop development-only work; start producing real videos** (PENDING; fires when any of M-LFE-03 is implemented; now: M-LFE-03 is NOT_STARTED).
  Fires only when ALL of these have test_run or observation evidence on M-LFE-03:
  - RC-1: Source footage is processed through the editing pipeline (ingest, understanding, plan) by the pipeline itself.
  - RC-2: A validated edit plan is produced and a Resolve timeline is built from it.
  - RC-3: A complete long-form output is rendered.
  - RC-4: Initial automated QC and export verification are completed on that output.
  - RC-5: Originals are preserved (verified unchanged) and the project state stays recoverable throughout.
  When it fires: The first end-to-end long-form pipeline is ready for real-world validation. Stop development-only work and start producing real videos: only real recordings can show whether the editing is good, and the finished long-form videos become the source material for Phase 7 short-form repurposing. This is readiness to begin validation, not proof that production-quality editing has been achieved.
  Notification: In the repository, `governance validate` (it fails once the trigger fires while the gate is PENDING) and the generated SESSION_HANDOFF.md are the reminders. REPORTED by Lukas, not verified by Claude: a weekly ChatGPT automation named "Phase 6 Readiness Check" is scheduled inside ChatGPT. NOT VERIFIED: that this automation can read the private repository or has completed any check; no completed run is recorded here. The automation does not trigger, replace or acknowledge the gate; only milestone evidence and validation trigger it and only Lukas acknowledges it.

## Verified baseline

- Command: `cd orchestrator && python -B -I -m unittest discover -s tests`
- Result: 1166 tests, 0 failures, 0 errors, 1 skipped (2026-11-09; merged main in the primary folder after PR #1; the skip is test_symlink_source_refused (symlinks unavailable)).
- This is a point-in-time result tied to the commit above. Re-run before relying on it.

## Progress (computed from PROJECT_STATUS.json)

- Implementation: **67.1%**  
- Verification: **26.4%**  
- 29 milestones, total weight 164. Verification never exceeds implementation. Weights are PROPOSED: drafted by an AI session and not yet reviewed by Lukas, so these figures are provisional. 
- How to read them: *implementation* is the weighted share of milestones whose code exists (half credit if in progress); *verification* is the weighted share demonstrated at the level evidence supports. Neither measures effort, time left, or whether the product works on real footage.
- Milestones verified on reviewed real input: 0 of 29 (none).
- Milestones whose verification rests only on *reported* (not re-observed) evidence: none.

| Phase | Weight | Implemented | Verified |
|---|---:|---:|---:|
| Before Phase 4 | 10 | 0.0% | 0.0% |
| Governance | 6 | 100.0% | 37.5% |
| Phase 0 | 5 | 100.0% | 50.0% |
| Phase 1 | 10 | 100.0% | 50.0% |
| Phase 2 | 22 | 72.7% | 29.5% |
| Phase 3 | 21 | 47.6% | 16.7% |
| Phase 4 | 22 | 77.3% | 25.0% |
| Phase 5 | 26 | 92.3% | 25.0% |
| Phase 6 | 22 | 40.9% | 29.5% |
| Phase 7 | 8 | 50.0% | 25.0% |
| Phase 8 | 6 | 50.0% | 25.0% |
| State foundation | 6 | 100.0% | 25.0% |

## Milestones

| ID | Title | Weight | Implementation | Verification level |
|---|---|---:|---|---|
| M-AST-01 | Asset Agent offline foundation | 6 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-AST-02 | Asset acquisition, providers and licence verification | 5 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-CRD-01 | Creative Director offline foundation | 6 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-CRD-02 | Creative Director on real transcripts with Research and Creator DNA | 4 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-DNA-01 | Creator DNA evidence store and confidence model | 6 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-DNA-02 | Creator DNA learned from real recordings | 8 | NOT_STARTED | NONE (NOT_STARTED) |
| M-DNA-03 | Creator-facing review of transcripts, speakers and traits | 3 | NOT_STARTED | NONE (NOT_STARTED) |
| M-EDT-01 | Validated edit-plan schema and Editor planning workflow | 8 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-EDT-02 | High-level validated Resolve wrapper | 8 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-HRD-01 | Production hardening | 6 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-INF-01 | Canonical GitHub repository and safety configuration | 3 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-INF-02 | Governance layer and deterministic progress calculation | 3 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-ING-01 | Hybrid media ingestion and inventory | 5 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-INT-01 | End-to-end Phase 2 to 3 run on one real recording of the creator | 6 | NOT_STARTED | NONE (NOT_STARTED) |
| M-INT-02 | Resolve the media_analysis and speaker_attribution dependency cycle | 2 | NOT_STARTED | NONE (NOT_STARTED) |
| M-INT-03 | Reconcile the two shot detectors | 2 | NOT_STARTED | NONE (NOT_STARTED) |
| M-LFE-01 | Long-form autonomous assembly in Resolve | 10 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-LFE-02 | Review render, QC loop and export verification | 8 | IN_PROGRESS | INTEGRATION (IN_PROGRESS) |
| M-LFE-03 | First end-to-end long-form pipeline ready for real-world validation | 4 | NOT_STARTED | NONE (NOT_STARTED) |
| M-MED-01 | Media analysis foundation | 6 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-MED-02 | Transcription engine and time-aligned transcripts | 6 | IN_PROGRESS | NONE (NOT_STARTED) |
| M-RSR-01 | Research Agent offline foundation | 6 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |
| M-RSR-02 | Live research providers and pipeline integration | 5 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-RSV-01 | Resolve Free scripting, bridge and MCP baseline | 5 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-RSV-02 | Safe, validated Resolve operations | 10 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-SFE-01 | Short-form repurposing and vertical export | 8 | IN_PROGRESS | UNIT_ISOLATED (IN_PROGRESS) |
| M-SHT-01 | Shot, transition and candidate detection with CLI | 5 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-SPK-01 | Speaker attribution and Creator DNA eligibility | 4 | IMPLEMENTED | INTEGRATION (IN_PROGRESS) |
| M-STA-01 | Persistent project state, checkpoints, handoff and recovery | 6 | IMPLEMENTED | UNIT_ISOLATED (IN_PROGRESS) |

## Active tasks

| Task | Owner | Branch | Status | Lease expires | Owns |
|---|---|---|---|---|---|
| T-EDT-001 Validated edit-plan schema and Editor planning workflow (M-EDT-01, offline) | claude:repository-coordinator | `task/t-edt-001-edit-plan` | ACTIVE | 2026-11-23T17:00:00+00:00 | orchestrator/edit_plan/, orchestrator/tests/test_edit_plan.py, AI_Creator_Studio_Documentation/EDITING_ENGINE.md |
| T-DEV-077 dev_supervisor: the test runner started by worker_tests keeps its output in a log and the interrupted note shows its tail | claude:main-coordinator | `task/t-dev-077-runner-log` | ACTIVE | 2026-11-26T16:29:16+00:00 | orchestrator/dev_supervisor/testreq.py, orchestrator/dev_supervisor/worker_tests.py, orchestrator/tests/test_dev_testreq.py, orchestrator/tests/test_dev_worker_tests.py |
| T-PRD-001 Production pipeline: orchestrator that runs a project from ingest to delivery | claude:repository-coordinator | `task/t-prd-001-production-pipeline` | ACTIVE | 2026-12-25T01:50:07+00:00 | orchestrator/production/, orchestrator/tests/test_production.py, orchestrator/tests/test_production_e2e.py, AI_Creator_Studio_Documentation/WORKFLOW.md, AI_Creator_Studio_Documentation/TECHNICAL_ARCHITECTURE.md, AI_Creator_Studio_Documentation/AGENTS.md, AI_Creator_Studio_Documentation/PRODUCTION_PIPELINE.md, AI_Creator_Studio_Documentation/README.md |
| T-EDT-003 Editor Agent: pacing, repeats, protected pauses, captions and B-roll placement over the edit plan | claude:repository-coordinator | `task/t-edt-003-editor` | ACTIVE | 2026-12-25T01:50:09+00:00 | orchestrator/editor/, orchestrator/tests/test_editor.py |
| T-ASM-001 Timeline assembly: build and verify a Resolve timeline from a validated edit plan (M-EDT-02) | claude:repository-coordinator | `task/t-asm-001-timeline-assembly` | ACTIVE | 2026-12-25T01:50:11+00:00 | orchestrator/timeline_assembly/, orchestrator/tests/test_timeline_assembly.py |
| T-REN-001 Local FFmpeg renderer for validated edit plans: review copies and offline output | claude:repository-coordinator | `task/t-ren-001-local-render` | ACTIVE | 2026-12-25T01:50:14+00:00 | orchestrator/local_render/, orchestrator/tests/test_local_render.py |
| T-QC-001 Quality control: technical and editorial checks of a render against its edit plan, issue reports and a bounded revision loop (M-LFE-02) | claude:repository-coordinator | `task/t-qc-001-quality-control` | ACTIVE | 2026-12-25T01:50:16+00:00 | orchestrator/quality_control/, orchestrator/tests/test_quality_control.py, AI_Creator_Studio_Documentation/QUALITY_CONTROL.md |
| T-SFE-001 Short-form derivation: standalone vertical cutdowns with hook, context and payoff checks (M-SFE-01) | claude:repository-coordinator | `task/t-sfe-001-short-form` | ACTIVE | 2026-12-25T01:50:18+00:00 | orchestrator/short_form/, orchestrator/tests/test_short_form.py |
| T-TRN-001 Transcription engines behind the provider interface: local whisper.cpp through ffmpeg, transcript import and an engine evaluation tool | claude:repository-coordinator | `task/t-trn-001-transcription-engines` | ACTIVE | 2026-12-25T01:50:20+00:00 | orchestrator/transcription_engines/, orchestrator/tests/test_transcription_engines.py |
| T-RSR-002 Live research providers: Wikipedia, Crossref, arXiv and a brief builder for the pipeline (M-RSR-02) | claude:repository-coordinator | `task/t-rsr-002-research-providers` | ACTIVE | 2026-12-25T01:50:22+00:00 | orchestrator/research_providers/, orchestrator/tests/test_research_providers.py |
| T-AST-005 Asset sources: Wikimedia Commons adapter, locally generated graphics and a needs-to-manifest resolver (M-AST-02) | claude:repository-coordinator | `task/t-ast-005-asset-sources` | ACTIVE | 2026-12-25T01:50:25+00:00 | orchestrator/asset_sources/, orchestrator/tests/test_asset_sources.py |
| T-PRD-002 Mission records: package ownership entries, status and roadmap reconciliation, mission record | claude:repository-coordinator | `task/t-prd-002-mission-records` | ACTIVE | 2026-12-25T03:15:24+00:00 | ACTIVE_TASKS.json, PROJECT_STATUS.json, SESSION_HANDOFF.md, CHANGELOG.md, coordination/mission-2026-12-24/, AI_Creator_Studio_Documentation/ROADMAP.md, AI_Creator_Studio_Documentation/DECISIONS_AND_OPEN_QUESTIONS.md |
| T-DEV-079 dev_supervisor: several workers at once and the whole task cycle, shown on a disposable repository | claude:repository-coordinator | `task/t-dev-079-worker-cycle` | ACTIVE | 2026-12-25T15:22:25+00:00 | orchestrator/dev_supervisor/orchestrate.py, orchestrator/dev_supervisor/dispatch_routing.py, orchestrator/dev_supervisor/config.py, orchestrator/dev_supervisor/cli.py, orchestrator/dev_supervisor/snapshot.py, orchestrator/dev_supervisor/WORKER_CYCLE.md, orchestrator/dev_supervisor/WORKER_DISPATCH.md, orchestrator/tests/test_dev_orchestrate.py, orchestrator/tests/test_dev_dispatch_routing.py, orchestrator/tests/test_dev_cli.py, orchestrator/tests/test_dev_snapshot.py, orchestrator/tests/test_dev_docs.py |
| T-PRD-003 Records of the continuation mission of 2026-12-24 | claude:repository-coordinator | `task/t-prd-003-continuation` | ACTIVE | 2026-12-25T15:22:25+00:00 | coordination/mission-2026-12-24b/, AI_Creator_Studio_Documentation/RESOLVE_LIVE_TEST.md, AI_Creator_Studio_Documentation/REAL_FOOTAGE_TEST.md |
| T-DSH-003 Orbit explains its progress figure | claude:repository-coordinator | `task/t-dsh-003-explain-progress` | ACTIVE | 2026-12-25T15:22:25+00:00 | dashboard/desktop/, orchestrator/tests/test_dashboard_app.py |
| T-RSR-003 Reading sources: retrieval, extraction, claims with evidence, contradictions | claude:repository-coordinator | `task/t-rsr-003-source-reading` | ACTIVE | 2026-12-25T15:22:25+00:00 | orchestrator/source_reading/, orchestrator/tests/test_source_reading.py |
| T-SCR-001 Outline for a recording from research and the creator's idea | claude:repository-coordinator | `task/t-scr-001-outline` | ACTIVE | 2026-12-25T15:22:25+00:00 | orchestrator/outline/, orchestrator/tests/test_outline.py |
| T-DNA-003 Creator preferences learned from feedback on finished videos | claude:repository-coordinator | `task/t-dna-003-preferences` | ACTIVE | 2026-12-25T15:22:25+00:00 | orchestrator/creator_preferences/, orchestrator/tests/test_creator_preferences.py |

Leases are not judged here (this file never reads the clock): run `cd orchestrator && python -B -m governance leases` to list expired ones.

## Package ownership

| Package | Owner | How established |
|---|---|---|
| `creator_state` | UNRESOLVED | UNRESOLVED - built by earlier sessions (state, ingestion, shot detection); Lukas has not named a current owner |
| `media_analysis` | UNRESOLVED | UNRESOLVED - shared between the Creator DNA and earlier media work; deliberately left open until subsystem boundaries are reviewed |
| `speaker_attribution` | UNRESOLVED | UNRESOLVED - written alongside Creator DNA on 2026-11-09 but no owner named; its import cycle with media_analysis (M-INT-02) needs one owner |
| `cross_package_tests` | UNRESOLVED | UNRESOLVED - test files spanning media_analysis, speaker_attribution and creator_dna |
| `creator_dna` | claude:creator-dna-stream | REPORTED - Lukas's brief names Creator DNA as one of four subsystem assignments; the stream identity is assumed, confirm it |
| `research` | claude:research-stream | ASSIGNED - Lukas explicitly authorized claude:research-stream to act as Research owner for Assignment 6 on 2026-11-17 (relayed in session; recorded by claim PR #32 and its start update) |
| `assets` | claude:asset-recovery | ASSIGNED - Lukas confirmed on 2026-11-17 that claude:asset-stream is abandoned and authorized the takeover of T-AST-001 by claude:asset-recovery (task T-AST-002) |
| `creative_director` | claude:creative-director-stream | REPORTED - Lukas's brief names the Creative Director as one of four subsystem assignments; the stream identity is assumed, confirm it |
| `governance` | claude:governance-session | ASSIGNED - Lukas assigned the governance migration to this session on 2026-11-09 |
| `resolve_executor` | claude:resolve-stream | ASSIGNED - Lukas assigned T-RSV-002 (safe Resolve execution layer, M-RSV-02) directly in session on 2026-11-17 |
| `dev_supervisor` | claude:repository-coordinator | ASSIGNED - Lukas authorized issue #44 (autonomous development supervisor) on 2026-11-18; built by wave w03-dev-supervisor; development-time infrastructure, not a video-production agent |
| `edit_plan` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `editor` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `timeline_assembly` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `local_render` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `quality_control` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `short_form` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `transcription_engines` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `research_providers` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `asset_sources` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `production` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's mission of 2026-12-24, which authorizes implementing the missing roadmap subsystems; Lukas may reassign it |
| `source_reading` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's continuation mission of 2026-12-24, which asks for this subsystem; Lukas may reassign it |
| `outline` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's continuation mission of 2026-12-24, which asks for this subsystem; Lukas may reassign it |
| `creator_preferences` | claude:repository-coordinator | ASSIGNED - registered by Main (claude:repository-coordinator) under Lukas's continuation mission of 2026-12-24, which asks for this subsystem; Lukas may reassign it |

Unresolved ownership: `creator_state`, `media_analysis`, `speaker_attribution`, `cross_package_tests`. Touching these needs an integration agreement (see PROJECT_OPERATING_PROTOCOL.md).

## Blockers and open questions

- **M-MED-02** blocked by: Decision Q11 (transcription engine) has not been made.
- Weights and milestone granularity in this file need Lukas's review (weights_status).
- Ownership of the creator_state, media_analysis and speaker_attribution packages is UNRESOLVED (ACTIVE_TASKS.json package_owners).
- Q11: which transcription engine. No engine is chosen. Local experiments on one real recording exist (E-OBS-LOCAL-TRANSCRIPTION-EXP); the engine text and the creator's listening notes disagree and the discrepancy is unresolved.
- CLAUDE.md, INGESTION.md and SHOT_DETECTION.md still say ingestion and shot detection were tested on synthetic media only, but a real file was ingested (2026-11-08) and shot-detected (2026-11-09) in Projects/my-first-test. Lukas to confirm this was intended and to review the results; those documents belong to the creator_state owner (UNRESOLVED) and were not edited here.
- Q33 (when the understand stage may complete) and Q35 (two shot detectors) remain OPEN in DECISIONS_AND_OPEN_QUESTIONS.md.
- The repository became public on 2026-11-17. Branch protection on main is configured and read back (E-OBS-PROTECTION-0001): pull request required, `validate` required and up to date, administrators included, no force-push or deletion; merge-commit-only remains procedural. A public repository makes everything committed world-readable: Lukas to confirm that is intended for design documents and history.
- Worktree access to the git-ignored Projects/ is only partly tested: the read-only `creator_state --root <primary> list` worked from a worktree and changed nothing (observed 2026-11-09). Every other command and any write are NOT TESTED; the serialization rule stays in force.
- Milestone-triggered user action G-FIRST-REAL-VIDEO is PENDING (see user_action_gates).
- REPORTED by Lukas (not independently verified): ChatGPT retrieved all five canonical files from main through the GitHub connector. Whether it can create branches or pull requests is not recorded.

## Next actions

1. Lukas: a first controlled test on a real recording of 2 to 3 minutes (AI_Creator_Studio_Documentation/REAL_FOOTAGE_TEST.md); the pipeline is on main and has only seen generated media.
2. Lukas: start the in-app Resolve bridge once (AI_Creator_Studio_Documentation/RESOLVE_LIVE_TEST.md) so that production and timeline_assembly can be tested live on a disposable project; this is the next step towards M-LFE-03.
3. Lukas reviews the milestone weights, the proposed finer scale of progress (coordination/mission-2026-12-24b/PROGRESS_REVIEW.md) and the package owners.
4. Decide Q11 (transcription engine) so M-MED-02 can be finished; it unblocks real-input work for Creator DNA and Creative Director.
5. Lukas decides whether to approve the milestone weights (weights_status) and who owns the UNRESOLVED packages.
6. Lukas to confirm, in ChatGPT, that the weekly "Phase 6 Readiness Check" automation can read the repository (public since 2026-11-17) and to report the result of its first completed run; until then its successful access is NOT VERIFIED.
7. Deferred from wave w01 (waves/w01-acquisition-providers-review/DEFERRED.md): Research providers (M-RSR-02, offline and transport-injected) to be scheduled in a future wave after PR #32 lands or is withdrawn, and the Creator review workflow (M-DNA-03) after PR #34 lands or is withdrawn; Q30 and Q39 (review workflow shape, how the creator is identified) remain decisions for Lukas.
8. Lukas: decide whether Resolve renders may be written into CreatorStudio\Projects (bridge output allowlist; currently only the Movies folder). Needed before long-form renders inside project folders.

## Where things live

- Rules and procedures: `PROJECT_OPERATING_PROTOCOL.md`
- Status and evidence: `PROJECT_STATUS.json` (authoritative for milestone status)
- Tasks, leases, ownership: `ACTIVE_TASKS.json`
- Design and decisions: `AI_Creator_Studio_Documentation/` (MASTER, ROADMAP, DECISIONS_AND_OPEN_QUESTIONS)
- Environment and tools: `AI_Creator_Studio_Documentation/ENVIRONMENT.md`, `TOOLS.md`
