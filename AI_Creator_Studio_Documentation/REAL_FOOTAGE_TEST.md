# First controlled test on real footage

**Status: NOT RUN.** The production pipeline has only run on generated media; the commands of part 3 were rehearsed that way on 2026-12-26, with an English and a Croatian transcript file and with Whisper on an English computer voice (no Croatian speech). (Ingestion and shot detection ran once on one
real file in November 2026; that result has not been reviewed.) This is a small step before `FIRST_REAL_VIDEO_CHECKLIST.md` and does not
replace it. It needs one recording made for this test and Lukas's clear permission for exactly that file. Older recordings
(`MVI_0879.MOV`, `MVI_0890.MOV`) are not used.

## 1. The recording: 2 to 3 minutes

One person, one camera, constant frame rate, ordinary room, the usual microphone. Talk about something you know. Please include:

- a beginning that raises a question and an ending that answers it;
- one long pause (about 4 seconds) and one sentence you start twice;
- one sentence spoken fast and one quietly;
- showing something with your hands for about 10 seconds;
- 10 seconds of silence at the end.

Write down what must not be cut. Nobody else in the picture, no music, nothing private.

## 2. Preparation

1. Copy the file to `Incoming/real-test-1/camera/` yourself and keep a second copy elsewhere.
2. Say: "You may use `Incoming/real-test-1` for the test".
3. Croatian words: until J.A.R.V.I.S. supplies its engine, choose the local Whisper model or give a transcript (SRT) that you corrected. The recogniser's
   mistakes are not the editor's; with a corrected transcript the two can be judged apart.

## 3. The run (from `orchestrator/`)

```powershell
python -B -m upload_checks incoming ..\Incoming\real-test-1       # plays the file through, changes nothing: ok, look, unknown or refused, with the reason
python -B -m creator_state incoming-inspect real-test-1          # changes nothing; look at frame rate, sound and warnings
python -B -m production start ..\Incoming\real-test-1 --project real-test-1 --title "Real test 1" --no-run
python -B -m production set real-test-1 language=hr captions=true whisper_model=<model file>
python -B -m production run real-test-1 --until understand       # recognises the words, then asks who speaks (exit code 2): read the transcript first
python -B -m production attribute real-test-1 --all --by human:Lukas
python -B -m production run real-test-1
```

With a corrected transcript instead of Whisper, leave out `whisper_model` and give the name of the recording and the file, in exactly this form (forward slashes):

```powershell
python -B -m production set real-test-1 'transcripts={\"<recording>.MOV\": \"C:/<folder>/<transcript>.srt\"}'
```

If the last command answers `STORY_NOT_PLANNABLE`, the message says how to mark the important moments; that is a normal question.
If it answers `QC_FAIL`, there is no video yet; the reasons with their times are in `Projects/real-test-1/qc/review_qc.md` or, when the final video was refused, in `final_qc.md` beside it.
Stop and report at any changed original or blocked stage. Do not work around it.

A phone usually records with a changing frame rate (`VARIABLE_FRAME_RATE`). Then make a copy with a constant one, outside `Incoming/`, and start the
project with the folder of the copy instead; the original is only read:
`python -B -m upload_checks make-constant "..\Incoming\real-test-1\camera\<file>" --out "<another folder>"`. How such files are handled by default is
still your decision (Q22).

## 4. What is measured

| Question | How |
|---|---|
| Are the originals unchanged? | `python -B -m creator_state verify-sources real-test-1 --deep` before and after |
| How good is the transcript? | count wrong, missing and invented words in one minute; note the times |
| Was speech cut that should stay? | compare the transcript with the edit's decision list; every removed second is listened to |
| Were the long pause and the double start handled? | by ear at both places |
| Are captions right, readable and in time? | watch once with and once without sound |
| Did quality control raise false alarms, or miss something you see? | each finding is marked right or wrong by a person |
| Are the shorts understandable alone? | someone who has not seen the long video judges them |
| How long did it take, how much disk space? | times per stage in `REPORT.md`, size of the project folder |
| Would you publish it? | yes, no, or "yes if ...": in your own words |

## Optional, for this or a later run

- `--set asset_library=<folder>`: approved files of the own library are offered to the editor when their words are said. Files that wait for approval are never used; the report names those that would fit and how to approve them.
- `--set references=<folder>`: writes `analysis/reference_notes.md`, what the recorded reference videos do and how the recording compares. It changes no cut.
- A file approved after the asset stage has finished is used only when that stage is opened again: `python -m creator_state reopen-stage <slug> asset_acquisition "<reason>"`; later stages are done again too.

## 5. After it

- Your remarks go into `creator_preferences` (`python -B -m creator_preferences --store <folder> ask`). One video changes nothing in general yet.
- Every defect becomes a test with generated media that shows the same fault. The recording never goes into the repository.
- Result, times and your verdict are recorded as evidence, the bad ones too. Only then come a 10-minute recording, several clips, and Resolve as the backend.

## Known weak spots to look at

Croatian recognition; `attribute --all` makes every line yours and replaces earlier statements, so mark somebody else's words **after** it, before the last `run`:
`python -B -m production attribute real-test-1 --all --other --from <s> --to <s> --by human:Lukas`; shorts are framed around the middle or a given position, not a detected face, or around the moving place when the camera stands still;
a restart in the middle of a line is only suggested; quality control of a 10-minute 1080p video takes minutes.
