# timeline_assembly: a validated edit plan becomes a Resolve timeline (T-ASM-001, M-EDT-02)

**Evidence level: offline unit tests against `FakeResolve` only. NOT TESTED against a live Resolve, never used on real
footage.** Standard library only (Python 3.14). Plan contract: `edit-plan/0.2`.

```
plan ─▶ prepare (validate_plan, to_executor_requests, executor validation with the real policy; sends nothing)
     ─▶ state directory (plan hash + project, executor journal) ─▶ Executor, group by group, save + snapshot after each
     ─▶ readback of the whole timeline ─▶ compared with the plan ─▶ AssemblyResult
```

| Module | Role |
|---|---|
| `prepare.py` | the gate, the ordered steps, what the timeline must hold (`expected_items`, derived from the plan and not from the requests, so the mapping is checked too) |
| `state.py` | `assembly_state.json`, the journal, the list of uncertain operations, `resolve_uncertain` |
| `readback.py` | reads the timeline and lists every difference |
| `assembler.py` | `assemble`, `render_timeline` |

## Use (with `orchestrator/` on `sys.path`)

```python
r = assemble(plan, adapter, project_name="My project", state_dir=d, media_roots=(media_dir,), output_roots=(out_dir,),
             transcript=None, create_project=False)       # -> AssemblyResult(ok, status, plan_hash, operations,
                                                          #    differences, problems, notices, uncertain, readback_done)
v = render_timeline(plan, adapter, project_name="My project", state_dir=d, media_roots=(media_dir,),
                    output_roots=(out_dir,), timeout_seconds=3600)      # -> TimelineRenderResult(ok, status, outputs, ...)
resolve_uncertain(d, key, applied=True, note="the clip is on V2 at 01:00:04:00")
```

```
python -B -m timeline_assembly plan.json --state-dir D                      # dry run: prints the operations
python -B -m timeline_assembly plan.json --state-dir D --live --yes --media-root M [--project P] [--output-root O] [--transcript T]
```

`--live` uses `LiveResolveAdapter` and is **NOT TESTED**. Other option: `--create-project`. A plan with captions is refused
without the transcript (`CAPTION_UNVERIFIED_NO_TRANSCRIPT`; command line `--transcript FILE`): a quote nobody can check
is not placed. A plan with exports needs `--output-root` even for assembly, because an export outside the allowlist is
a plan error.

| Status | Meaning | What to do |
|---|---|---|
| `assembled`, `rendered` | every step finished and the readback / file check found no difference | |
| `refused` | a gate stopped the call before any change | fix what `problems` says |
| `failed` | an operation did not succeed; its effect is known | fix the cause, call again with the same arguments. After a failed title first delete the nested timeline that `problems` names (`TITLE_TIMELINE_LEFTOVER`) |
| `blocked_uncertain` | an operation may or may not have reached Resolve | inspect as `uncertain[].inspect` says, make the call in `uncertain[].record_with`, call again |
| `differs` | the timeline is not what the plan, or the finished steps, say | see `differences`; repair by hand and save the project, or start over (below) |

## Rules
* **One state directory per plan and project.** Another plan hash or project is refused, and so is a damaged journal.
  `assembly_report.json` there is the last result of `assemble` or `render_timeline` (field `call`) for this plan and
  project. Not written: a call that finds another plan's or project's directory, or an unreadable `assembly_state.json`.
  A state directory inside a media root is refused.
* **Starting over** with the same plan: delete by hand, in Resolve, the timeline AND the nested title timelines
  (`Title <plan id>-<hash>-...` in the media pool), then use a new state directory. Titles left over are detected and
  named before the first change; nothing in Resolve is ever deleted automatically.
* **Resume.** A finished operation is never sent again (executor idempotency keys). Before a resumed run sends
  anything, the finished part is compared with Resolve, so a lost, moved, foreign or wrongly placed item stops the run
  instead of being built upon. This also catches a wrong answer given to `resolve_uncertain`.
* **An operation without a recorded result is never repeated automatically**, a save included.
* **Existing work is not touched.** The project must be open under the expected name. An existing timeline that this
  state directory did not complete is refused. `create_project=True` is explicit and refused for an existing name.
* **Order:** project, timeline, tracks, media, segments, transforms, titles and captions, markers. After each group the
  project is saved and a snapshot goes to `checkpoints/`. After the import the media rates are compared with the plan.
* **Titles and captions over 5 s** (the Text+ limit) arrive from `edit_plan` as consecutive titles with the same text;
  notice `CAP_TITLE_SPLIT`. Every part is read back.
* **Renders** need a complete assembly and a fresh readback without differences. Destination and file rules are the
  executor's: nothing is overwritten. An export that finished before is only checked again.

## What the readback compares
Timeline rate, size, start frame and timecode, end frame; track counts; each used file once in the media pool at the
plan's rate; per item track, start, end, media file; source start of video and audio items; Zoom, Pan and Tilt of every picture
(identity when the plan states none); rotation, opacity and crop at their defaults; title and caption text; marker frame, colour, name, note, duration; anything on
the timeline that is not in the plan.

It **cannot see** (`readback_cannot_see` in the result):
* size and position of titles and captions: they are sent, but the adapter only reads the text back;
* the source start of an audio item for which Resolve returns none (notice `AUDIO_START_UNREADABLE` names it), and source
  end frames (not reliable on this Resolve build). Whether a live Resolve returns the source start of audio items
  correctly is NOT TESTED; if it does not, assembly reports `differs`;
* disabled clips, flip, colour, Fusion effects, audio level, transitions;
* the picture and sound themselves: only a render can show those.

## Known limits
* Video and audio of a segment are placed in sync but are **not linked** (notice `AV_NOT_LINKED`).
* Pan and Tilt read back exactly, but Resolve's units are reported not to be pixels for clips narrower than the timeline
  (`RESOLVE_INTEGRATION.md`), so the visible position is unproven.
* Audio gain, dissolves, subtitle tracks and stills are refused by the plan's capability gate.
* In a project without timelines the executor sets the project frame rate to the plan's.
* Source files are not hashed here; `content_hash` is `quality_control`'s check.
* No lock: do not run two assemblies on one state directory at the same time.
* If Resolve closes without saving, the steps after the last group save are lost while the journal calls them done. The
  next run reports `differs`; there is no automatic rebuild.
* The executor journals the items of a track for every placement, so the journal grows with the square of the length.
  A live run also reads each item through the bridge; its speed is unknown.

## Requests to `resolve_executor`
1. A read request for title text, size and centre and for item properties. The readback calls the adapter's read methods
   for title text and transforms itself, and cannot check title size and position at all.
2. `Journal` reads its whole file again for every request. With 100 segments that took 14.5 s instead of 1.4 s; the
   `CachedJournal` here would be better placed there.
3. Every `append_segment` record holds all items of the track; a shorter record would stop the quadratic growth.

## Observed (offline)
`cd orchestrator && python -B -I -m unittest discover -s tests -p test_timeline_assembly.py`: 43 tests, OK, 11 to
28 s depending on what else the machine does. They include a crash before every single operation followed by a resume, with the number of each kind of mutation
equal to an uninterrupted run. One ad hoc run with 300 segments against `FakeResolve`: 610 operations in 9 to 21 s, a
47 MB journal, 1.5 to 5.6 s for a repeated call.
