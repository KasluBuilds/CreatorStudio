# Handoff of the continuation mission, 2026-12-24

Labels: **implemented** (code with unit tests), **integrated** (runs inside the pipeline on generated media), **live** (used with the real service or
tool), **simulated** (a stand-in took part), **blocked** or **waiting** (needs Lukas). Nothing of this mission is VERIFIED,
and the pipeline has not run on real footage. (Ingestion and shot detection ran once on one real file in November 2026; Lukas has not reviewed that yet.)

## In one paragraph

One command turns a folder of footage into a checked long video, and into shorts when an idea has a hook and a payoff (the 10-minute run made none). It needs
a speech engine or a transcript, a named person who says who speaks, and marks for the important moments when the words do not show them; then it stops
and asks. That works on generated recordings from 12 seconds to 10 minutes. How good the result is on a real recording is unknown, because none was used.

## The twenty points

1. **Head of `main`:** see `git log -1 origin/main`. The tested state is `1b98ef1`; after it came #286 and #287. The status records are #288, merged after this record.
2. **Merged:** #266, #273 to #287 (see the log in `MISSION.md`) and #289, this record. After it, if their gates pass: #288 (status records), #290 and #291 (one README
   sentence each, merged), #292 (a speaker statement says which earlier one it replaces) and small pull requests that close finished tasks one by one.
   A finished task that is still ACTIVE in `ACTIVE_TASKS.json` only lacks that closing. `gh pr list` shows what is still open.
3. **Open and not of this mission:** #34 (another session's Creator DNA core) and #31 (rules for ChatGPT). Neither was touched.
4. **Branches and worktrees:** 169 worktrees and about 200 remote branches, nearly all from earlier missions. None was deleted or changed. 15 older ones hold
   uncommitted files (counted at 20:45); `pr124` (336 files), `dev-supervisor-main-terminal-host` (6) and `t-gov-003-final-closeout` (4) need a decision. This mission's worktrees: `t-prd-001-*`, `t-prd-002-*`, `t-prd-003-*`, `t-dev-079-*`, `t-dsh-003-*`,
   `t-rsr-003-*`, `t-scr-001-*`, `t-dna-003-*`, `t-sfe-001-*`, `t-qc-001-*`, `t-edt-003-*`, `t-trn-001-*`; all clean and pushed.
5. **43.0 % against 58.5 %:** the same calculation on an old and on an updated record. Orbit was right about the record; the record was old (`MISSION.md`).
6. **Progress now:** 67.1 % implementation and 26.4 % verification as soon as #288 is merged; until then `main` records 58.5 % and 20.9 %. The rule counts every started milestone as one half, which is generous. The
   independent review with a finer scale gives **55.7 %** (`PROGRESS_REVIEW.md`). Operational: 0 of 29 milestones.
7. **Pipeline:** integrated, on `main` (#285, #286). Eleven stages, resuming after a crash, redoing what a changed setting affects, precise questions to a
   person, a report that names the creator's sentences that were left out (a removed first take by its place only; of other people's lines up to 40, the rest in
   `content_map.json`). After a crash `.production.lock` may have to be deleted by hand; the message says so. Recordings with sound only are refused. Guide: `AI_Creator_Studio_Documentation/PRODUCTION_PIPELINE.md`. Backend `resolve`: simulated only.
8. **Captions and quality control:** short caption fragments are joined (#274); false alarms on long videos are gone (#266). The 10-minute recording that was
   refused before passed in the first round, with 19 minor remarks.
9. **Supervisor:** `dev_supervisor orchestrate` (#281) takes several tasks through selection, worktree, worker, tests, review, merge and closing, with bounded
   retries and recovery. Shown in a disposable repository with real git and real processes; **simulated**: workers, reviewer, provider errors, clock,
   pull requests and CI. On the real repository only a dry run ("nothing to do"). Orbit shows the cycle as live, stale, simulated or missing (#282, #284).
10. **Workers of this mission:** one builder and four reviewers, never more than three at a time; Main built the rest. Of the 15 reviewed pull requests
    from #266 to #287, 12 had to be corrected first (the pipeline before its pull request was opened). The most important finding: sentences of the creator could vanish without a word.
11. **Provider routing:** after repeated 429 or 503 the cycle moves to another verified zero-cost route of at least the same capability and records it;
    without one the task is blocked for a person. Shown with provoked errors, not with a live provider.
12. **Creator DNA:** no real profile exists, and none was invented. New: `creator_preferences` (#279) learns settings from the creator's remarks on
    finished videos (three projects, 75 % agreement), says why, and lets a person withdraw or erase them. Integrated; only generated feedback.
13. **Research and scripting:** live search and reading of open sources with exact quotes, differences and unanswered questions (#278); outlines with a source for
    every fact (#283, #287). No text for the creator to say is ever written. Quotes are unchecked until a named person checks them.
14. **Assets:** own library, drawn cards and charts, Commons search with quarantine and a person's attestation. CC BY-SA stays on hold until Lukas decides.
15. **Shorts and long form:** shorts with hook, payoff and context rules, rendered and checked; the subject's place is estimated from movement when the camera
    stands still (#280). People are not recognised.
16. **Tests:** 4370 in 70 files on `main` at `1b98ef1`, 0 failures, 5 skipped, 12 minutes; among them 9 end-to-end tests with real ffmpeg. Orbit: 117 pass.
    One further run used everything at once (local recognition of a synthetic voice, live research, outline, preferences, shorts): 4 min 18 s, quality
    control passed, one long video and one short.
17. **Live and simulated:** live were ffmpeg, the local recogniser, Wikipedia, Crossref and Europe PMC, and GitHub. Simulated: Resolve in the pipeline,
    provider errors, workers of the Supervisor test. Not used in this mission: real footage, paid services, Croatian speech.
18. **Waiting for Lukas:** see below.
19. **Remaining work:** see below.
20. **Commands to continue:** see below.

## Waiting for Lukas

1. A recording of 2 to 3 minutes of his own and permission for exactly that file (`REAL_FOOTAGE_TEST.md`). **This tells more than any further code.**
2. Starting the Resolve bridge once for a disposable project (`RESOLVE_LIVE_TEST.md`).
3. Decisions: speech engine until J.A.R.V.I.S. is ready (Q11), CC BY-SA pictures, loudness -14 LUFS, strict rule that a short needs hook and payoff, thresholds
   for preferences, weights and the finer progress scale, pull request #34.
4. Starting the Supervisor in his own PowerShell. `orchestrate` was not started for real.

## Remaining work

- First real recording, then the defects it shows. Then a live run with Resolve (needed for M-LFE-03).
- Croatian words: the engine of J.A.R.V.I.S. through `orchestrator/transcription_engines/ENGINE_PROTOCOL.md`.
- Known and not fixed: `creative_director` refuses a cold open that also pays off a callback (the pipeline retries without it and says so); a small inserted
  picture with text can make quality control `incomplete`; a figure without contrast filmed by hand next to a poster can be placed wrongly; in the report a
  note about caption times stands inside the list of omitted sentences; a task whose work was squash-merged by hand stays BLOCKED in the worker cycle.
- Not begun: job dashboard, cost measurement, trends, PDF sources, recognising people, platform upload checks, several full productions.

## Continue

```powershell
cd <the CreatorStudio folder>
git switch main; git pull --ff-only
cd orchestrator
python -B -m unittest tests.test_production_e2e                 # acceptance, about 8 minutes in one process
python -B -m production --help                                  # the pipeline
python -B -m dev_supervisor orchestrate                         # dry run of the worker cycle, writes nothing
python -B -m governance score                                   # recorded progress
```

A new Claude session: "Read `SESSION_HANDOFF.md` and `coordination/mission-2026-12-24b/HANDOFF.md` and continue with the first remaining item."

## How close is it to a genuinely good video from one request?

The way from footage to a clean, captioned, technically checked video works for simple generated talking videos. The judgement is weak: which moments matter
is decided by simple word rules or by a person's marks, and nobody has judged a result. Expect a usable first cut of a talking video that needs a person's eye,
not a finished video from a single request. B-roll, humour, pacing by feeling and Croatian speech are the largest gaps.
