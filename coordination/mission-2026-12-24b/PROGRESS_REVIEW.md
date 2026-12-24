# Independent review of progress, 2026-12-24

Judged by reading packages, tests and evidence, not by reading the recorded states. It describes `main` after the pull requests of this mission are
merged. **It changes no recorded number.** Nothing here is VERIFIED; only Lukas promotes a milestone.

## Which figure counts

`PROJECT_STATUS.json` → `computed`, calculated by `orchestrator/governance/status.py`, is the only authoritative figure. Orbit shows a copy of
it. See `MISSION.md` for why 43.0 % and 58.5 % were both right at their time.

Two weaknesses of the calculation:

1. "In progress" gives one half to a milestone that has just begun and to one that lacks only a real recording.
2. "Implemented" gives full credit to code that no other part uses.

The weights are PROPOSED since the beginning. They were not changed here, and changing them to reach a figure would defeat their purpose.

## What each milestone has reached

Partial: something useful exists. Implemented: complete against fakes. Integrated: part of complete pipeline runs on generated media. Real tool: has
worked with the real tool or service in its real place. Operational: real footage, judged by a person.

| Milestone | Title | Weight | Reached | Why |
|---|---|---|---|---|
| M-INF-01 | Canonical GitHub repository and safety configuration | 3 | Real tool | in daily use on GitHub; settings confirmed by Lukas only in part |
| M-INF-02 | Governance layer and deterministic progress calculation | 3 | Real tool | in daily use; every merge of the day passed through it |
| M-RSV-01 | Resolve Free scripting, bridge and MCP baseline | 5 | Real tool | bridge used live on 2026-11-18, disposable project |
| M-RSV-02 | Safe, validated Resolve operations | 10 | Real tool | 26 of 26 live checks, disposable project, generated media |
| M-STA-01 | Persistent project state, checkpoints, handoff and recovery | 6 | Integrated | every pipeline run uses it, also resume after a crash |
| M-ING-01 | Hybrid media ingestion and inventory | 5 | Integrated | start of every pipeline run; generated media |
| M-MED-01 | Media analysis foundation | 6 | Integrated | quiet gaps, speech spans and speaker data feed the edit; some analyses unused |
| M-MED-02 | Transcription engine and time-aligned transcripts | 6 | Partial | engine boundary and local fallback work; no engine chosen, no Croatian, no word times |
| M-SHT-01 | Shot, transition and candidate detection with CLI | 5 | Integrated | runs in the pipeline; the result informs little |
| M-DNA-01 | Creator DNA evidence store and confidence model | 6 | Implemented | store and confidence model; the pipeline can read it, no real profile exists |
| M-SPK-01 | Speaker attribution and Creator DNA eligibility | 4 | Integrated | only a named person can say who speaks; used in every run |
| M-DNA-02 | Creator DNA learned from real recordings | 8 | Not started | another stream has an open pull request (#34); no real recordings used |
| M-DNA-03 | Creator-facing review of transcripts, speakers and traits | 3 | Not started | feedback on finished videos (creator_preferences) is related, not this |
| M-RSR-01 | Research Agent offline foundation | 6 | Integrated | rules and packet used by search and reading |
| M-RSR-02 | Live research providers and pipeline integration | 5 | Integrated | live search and reading of sources work on small runs; no web search, no trends |
| M-AST-01 | Asset Agent offline foundation | 6 | Integrated | manifest and licence rules used by the pipeline |
| M-AST-02 | Asset acquisition, providers and licence verification | 5 | Partial | drawn graphics and quarantine work; no outside file has ever been attested and used |
| M-CRD-01 | Creative Director offline foundation | 6 | Integrated | plans the story in every run |
| M-CRD-02 | Creative Director on real transcripts with Research and Creator DNA | 4 | Partial | connected to research and DNA in code; no real transcript, no review by Lukas |
| M-EDT-01 | Validated edit-plan schema and Editor planning workflow | 8 | Integrated | plan and Editor drive every run, 10 minutes included |
| M-EDT-02 | High-level validated Resolve wrapper | 8 | Implemented | builds a timeline in a fake Resolve only |
| M-LFE-01 | Long-form autonomous assembly in Resolve | 10 | Partial | the assembly stage exists; never run in the real Resolve |
| M-LFE-02 | Review render, QC loop and export verification | 8 | Integrated | review, correction and final check with ffmpeg; the 10-minute run passed; not with Resolve exports |
| M-SFE-01 | Short-form repurposing and vertical export | 8 | Integrated | rendered, checked shorts; position of the subject only estimated; no platform checks |
| M-HRD-01 | Production hardening | 6 | Partial | resume, locks, superseded files; no dashboard, costs or repeated productions |
| M-INT-01 | End-to-end Phase 2 to 3 run on one real recording of the creator | 6 | Not started | needs a real recording and permission |
| M-INT-02 | Resolve the media_analysis and speaker_attribution dependency cycle | 2 | Not started | owner of the two packages is UNRESOLVED |
| M-INT-03 | Reconcile the two shot detectors | 2 | Not started | owner is UNRESOLVED |
| M-LFE-03 | First end-to-end long-form pipeline ready for real-world validation | 4 | Not started | needs a Resolve timeline in one complete run |

## The same with a finer scale (PROPOSED)

| Reached | Credit | Milestones | Weight | Part of the weight |
|---|---|---|---|---|
| Not started | 0 | 6 | 25 | 15.2 % |
| Partial | 0.3 | 5 | 31 | 18.9 % |
| Implemented | 0.6 | 2 | 14 | 8.5 % |
| Integrated | 0.75 | 12 | 73 | 44.5 % |
| Real tool | 0.9 | 4 | 21 | 12.8 % |
| Operational | 1 | 0 | 0 | 0.0 % |

With these credits and the present weights the result is **55.7 %**. The present rule gives 67.1 % for the same state, as proposed in #288 (58.5 % before the records of this
mission), because four milestones that were begun now count one half each. Nothing is operational: no part of the product has made a video from real
footage that a person judged. That one line says more than any percentage.

## Proposal for Lukas

1. Replace the two ladders by the one above, with written criteria per step and evidence for each step, in `status.py` and
   `PROJECT_OPERATING_PROTOCOL.md` (reserved files, so this needs your word).
2. Confirm or correct the weights once, before the first real video, and then leave them alone.
3. Show "nothing operational yet" next to the figure until the first real video has been judged.
