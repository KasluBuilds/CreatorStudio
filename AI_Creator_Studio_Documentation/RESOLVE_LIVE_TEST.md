# Live test in DaVinci Resolve: disposable project, generated media

**Status: NOT RUN for the production pipeline.** `resolve_executor` alone passed 26 live checks on 2026-11-18 (evidence `E-RSV-LIVE-0001`).
`timeline_assembly` and `production` with the backend `resolve` have only run against a fake Resolve. This test closes that gap.
Rehearsed on 2026-12-24 up to the point where Resolve is needed: the commands of parts B and C ran with the backend `local` and gave the results of section 3.

It uses generated media and new projects. It opens no existing project for editing and touches no footage. About 30 minutes; only one
session may use Resolve at a time.

## 1. What Lukas does

1. Save and close whatever is open in Resolve, then open the project `MCP_COMPATIBILITY_TEST`.
2. Menu **Workspace > Scripts > resolve_bridge**. Resolve keeps that script running; leave it so.
3. Tell the session: "the bridge is running, you may use Resolve for the disposable test".
4. Do not click in Resolve until the session says it has finished.

If the menu has no such entry, check the version: free Resolve 21.1 no longer lists Python scripts. The pinned version is 21.0.4.5; do not update.

## 2. What the session does (PowerShell, from `orchestrator/`)

Claim `resolve` as the exclusive resource in the task record first. `$out` must lie inside the bridge's allowed output folder, which is
the Movies folder of the user; read `allowed_output_roots` from the bridge configuration and never print the token in that file.

```powershell
$out = "$env:USERPROFILE\Movies\cs-live-test"
New-Item -ItemType Directory -Force $out, "$out\media", "$out\exports" | Out-Null

# A. the operations alone: must pass again before anything is built on them (exit code 0)
python -B -m resolve_executor.live_suite --out $out

# B. generated recording: moving picture, four tones as "sentences", quiet between them
ffmpeg -hide_banner -v error -n -f lavfi -i "testsrc2=s=1280x720:r=25:d=24" -f lavfi -i "sine=f=300:r=48000:d=24" `
  -af "volume=0:enable='between(t,5,6)+between(t,11,14)+between(t,19,20)'" -c:v libx264 -pix_fmt yuv420p -c:a aac "$out\media\clip.mp4"
@"
1
00:00:00,000 --> 00:00:05,000
Why does this short test recording exist at all?

2
00:00:06,000 --> 00:00:11,000
It holds four generated sentences and nothing else.

3
00:00:14,000 --> 00:00:19,000
Every sentence should still be complete in the edit.

4
00:00:20,000 --> 00:00:24,000
And that is the whole story of the test.
"@ | Set-Content -Encoding utf8 "$out\clip.srt"

# C. the whole pipeline with Resolve as the editor
$stamp = Get-Date -Format yyyyMMdd-HHmm
python -B -m production --root "$out\studio" start "$out\media" --project live --title "Live test" --no-run
@{ backend = "resolve"; resolve_project = "CS_LIVE_$stamp"; resolve_create_project = $true; resolve_output_dir = "$out\exports"
   transcripts = @{ "clip.mp4" = "$out\clip.srt" }; captions = $true; shorts = $false } |
  ConvertTo-Json | Set-Content -Encoding utf8 "$out\studio\Projects\live\production.json"
python -B -m production --root "$out\studio" attribute live --all --by human:test
python -B -m production --root "$out\studio" run live
python -B -m production --root "$out\studio" status live
```

## 3. What must be true

| Check | Where |
|---|---|
| Part A: every check passed | `<run>/evidence.json` |
| `resolve_assembly` is `completed`; read-back equals the plan | `Projects/live/resolve/`, the stage summary |
| The new project exists, all others are unchanged | project list before and after (read only) |
| The export passes quality control; captions are visible; no black frame | `Projects/live/qc/`, and a person watches the 22 seconds |
| The pause at 11 s is shortened (length 21.9 s instead of 24), no sentence is missing | `REPORT.md`, by ear |
| A second `run live` changes nothing | exit code 0, same file hashes |
| The generated original is unchanged | completion stage |

Recovery test, only after all that passed: change `captions` to `false`, start `run live`, and stop the bridge script in Resolve during
the assembly. Expected: `RESOLVE_UNCERTAIN` or a refusal, and nothing repeated by itself. Start the bridge again, look at the timeline, answer
the question and continue.

## 4. Afterwards

- Record the result with the evidence number in `RESOLVE_INTEGRATION.md`, also when it failed. A pass allows `IN_PROGRESS`/`INTEGRATION` for the
  milestones concerned, not VERIFIED: that is Lukas's decision.
- The test projects and `$out` stay until Lukas deletes them. Release the resource claim. Lukas stops the bridge and opens his own project again.

## 5. Stop at once when

after `CS_LIVE_...` was created, the open project is another one (before that, and after part A, `MCP_COMPATIBILITY_TEST` is open, which is right); a media path outside `$out` appears; Resolve shows a dialogue; or a check of part A fails.
