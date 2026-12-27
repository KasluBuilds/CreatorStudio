# Production Pipeline — one command from footage to a checked video

**Status:** implemented in `orchestrator/production/`, tested on synthetic media only. **NOT TESTED** on real footage or against a live DaVinci Resolve. Nothing here is VERIFIED.

The runner takes a project through the eleven stages of `creator_state` in order. It does not make creative decisions itself. It calls the specialised packages, records every stage, and stops with a precise next step when something is missing.

## Use

From `orchestrator/`:

```
python -B -m production start "<folder with footage>" --project <slug> --title "<title>" --set language=hr captions=true
python -B -m production attribute <slug> --all --by human:<name>     # you confirm that the creator is speaking
python -B -m production attribute <slug> --all --other --from <s> --to <s> --by human:<name>   # after it: somebody else speaks here
python -B -m production run <slug>                                   # continues where it stopped
python -B -m production status <slug>
```

`start` first plays every recording through (`upload_checks`; `--quick` reads only the headers) and says what is damaged, silent or unusual. It stops before anything is created when a main
recording (a video with picture and sound, or the ones in `dialogue_sources`) is refused; `--anyway` goes on. Other broken files are only named; a recording that cannot be read at all is one of them, so look at the list when your main recording is missing from it. The result is kept in `analysis/footage_check.json` and in the report.
Then it catalogues the footage in place. Originals are only read, and their content hash is checked again at the end.

`run` ends in one of three ways:

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | every requested stage is done or deliberately skipped | watch the result: `Projects/<slug>/final_exports/`, `short_form/`, `REPORT.md` |
| 2 | something only a person can supply is missing | the line `next:` says exactly what; then `run` again |
| 1 | a stage failed or a check refused the result | the message and `logs/` say why; nothing was delivered from that stage |

## What the pipeline asks a person

| Code | Question |
|---|---|
| `FOOTAGE_REFUSED` | A main recording is damaged, has a changing frame rate or was not finished. Nothing was catalogued; the lines above it say what to do. |
| `NO_SPEECH_ENGINE` | A configured engine cannot run; the message names the reason of each. |
| `NO_TRANSCRIPT` | Set `speech_engines=["jarvis.engine.json"]` for an engine of another project (`orchestrator/transcription_engines/ENGINE_PROTOCOL.md`), `whisper_model=<local model file>`, or `transcripts={"clip.mp4": "clip.srt"}`. Croatian recognition is to come from the J.A.R.V.I.S. project; it does not exist yet. The first engine that can run is used, and the report names those passed over. |
| `TRANSCRIPT_INVALID` | The transcript file is missing, damaged or does not fit the recording. |
| `FILE_NAME_AMBIGUOUS` | Two recordings have the same file name: write the place in the footage folder (`phone/clip.mp4`) instead. |
| `NO_PICTURE` | A recording with sound only cannot be edited yet. |
| `DISK_SPACE` | Rendering would probably fill the drive. The need is estimated from length and size. |
| `SPEAKER_UNKNOWN` | Who speaks? Only a person may say so, and nothing counts as the creator's words before that. |
| `STORY_NOT_PLANNABLE` | The planner found no moment to build on. Correct a copy of `analysis/moments-to-mark.json` and set `annotations=<file>`. Word rules (`story_signals`) have filled in the likely rows as suggestions (`model:` as annotator); a row counts as yours only with your name in `human:<name>`. Once you have changed the file it is never written over. The pipeline itself calls no language model. |
| `RESEARCH_SETTINGS` | A research setting cannot be used: the topic, the language, a service name or the search address. |
| `RESEARCH_PACKAGE_MISSING`, `_DAMAGED`, `_EMPTY` | The folder in `research_package` holds no finished package, the package no longer agrees with its stored pages, or it has no quote because nothing was found or no page could be read. `start --research` checks this before anything is created. |
| `PRICES_INVALID` | The price list cannot be read. |
| `RESOLVE_UNCERTAIN` | A Resolve step may or may not have happened. Look, record the answer, then continue. It is never repeated blindly. |
| `OUTPUT_CHANGED` and other audit codes | A finished result was changed or removed afterwards. |

## Stages

| Stage | Package | Result |
|---|---|---|
| ingest | `creator_state` | inventory with hashes |
| understand | `media_analysis`, `transcription_engines`, `speaker_attribution` | transcript, quiet gaps, shot boundaries, who speaks |
| research | `research_providers`, `source_reading` | sources for `research_topic` (also in the wordings of `research_forms`, and from `research_also` and `research_search`), opened within limits and `robots.txt`; quotes that match `research_questions`, differences between sources, unanswered questions; readable in `research/report.md`. Every fact stays `unverified`. With `research_package` the finished package is taken over instead and nothing is searched. Skipped without a topic and a package |
| creative_plan | `story_signals`, `creative_director`, `editor` | what word rules notice in the transcript (`analysis/story_signals.md`), story brief, draft edit plan, list of asset needs |
| asset_acquisition | `asset_sources` | manifest of usable assets. Files from outside need a named person's attestation; unmet needs are reported, not faked |
| plan_validation | `editor`, `edit_plan` | the validated edit plan and the reason for every edit decision |
| resolve_assembly | `timeline_assembly` | backend `resolve` only: the timeline, read back and compared with the plan. Skipped with a reason for backend `local` |
| review_iteration | `local_render` or Resolve, `quality_control` | review copy, checked and corrected up to `max_qc_rounds` renders |
| long_form_delivery | the same, `upload_checks` | `final_exports/long_form.mp4` and how it fits YouTube (`platform_checks.json`; a misfit is a warning). It gets there only after passing the final check; a refused file stays in `review_renders/`. When an earlier stage is done again, the old deliverables move to `superseded/<time>/` |
| short_form | `short_form`, `subject_detection`, `local_render`, `quality_control`, `upload_checks` | vertical shorts, each compared with the limits of its platforms; an idea without its own hook, payoff or context is refused with the reason, and a short that fails its check stays in `review_renders/` |
| completion | `creator_state`, `costs` | proof that the originals are unchanged, `costs/summary.txt` and `REPORT.md` |

## Two backends

- `local` (default): the plan is rendered with ffmpeg. This is a real video file, but **no Resolve timeline exists**, and the report says so.
- `resolve`: the plan is built and rendered in Resolve through `resolve_executor`. It needs `resolve_project` and `resolve_output_dir`. The folder must lie outside `Projects/`, because exporting there is still an open decision (`RESOLVE_INTEGRATION.md`). Every revision gets its own timeline and file. This path has only run against the in-memory fake. Shorts are rendered locally with both backends.

## Which words are kept

- With `annotations` that a person made or confirmed (`human:<name>`), the edit follows the story plan built on them.
- Without such a mark everything the creator said is kept in recording order, and only measured dead air and exact restarts are removed. Word rules or a model's suggestions alone may not throw speech away.
- A line is left out when nobody has said who speaks, when statements name two speakers for it, or when the picture ends before it does. The report names each such line, and also every line of the creator that the story plan did not choose.
- The edges of every recognised line are moved to where the measured sound begins and ends, so a pause that the recogniser counted to a sentence can be shortened. The saved transcript is not changed. A pause or a restart in the middle of a line is only suggested in `REPORT.md`, because there are no word times.
- Words are never written or reordered inside a sentence. Captions quote the transcript, and the report says how many lines nobody has reviewed.

## From a trend to a project

```
python -B -m topic_sources collect --store <store>                          # what public sources offer; daily, so that there is a history
python -B -m topic_radar report --store <store> --interest "..." --out <folder>       # ranked topics with reasons
python -B -m topic_radar choose --report <folder>/report.json --topic <id> --angle "..." --audience "..." --question "..." --by human:<name> --out choice.json
python -B -m research_package build --choice choice.json --out <package>    # quotes, sources, outline, talking points
python -B -m production start "<footage>" --research <package>              # the project takes all of it over
```

You choose the topic, the angle and the questions; no program does. `--research` sets the topic, questions, audience and outline of the package and takes its research over after checking it against its stored
pages; report, facts and texts are made again from what was checked, so changes by hand in those files do not come in. Nothing is searched a second time. `--set` still wins. Read the package before filming: nobody has checked its quotes. `REPORT.md` names the files to read and the
sensitive points; a package whose day to renew has passed, and questions that were changed after it was built, are warnings. Outline and package are read where they are: do not move the folder.

## Before and after the video

- `outline=<file>` compares the outline written before filming (`outline` package) with the transcript. The report names what was planned and not found. The edit is not changed.
- `references=<folder>` (usually `Research/references`, made by `reference_analysis`) writes `analysis/reference_notes.md`: what measured videos of others suggest, with the video and the
  measurement behind each line, and the pace of the draft beside theirs. The edit is not changed. New records are read when the creative plan is made again.
- `asset_library=<folder>` (for files found by `asset_hunt`: `Assets/library`) lets the edit use files that a named person approved. The others stay unused.
  When the words of a picture or clip that waits for approval are said, the run and `REPORT.md` say so (`NOT USED: library file ...`), with the reason and how to approve it. They also say when
  approval would not help: the file is missing or was changed, it is on hold, or its licence does not fit. Rejected files, music and sounds, and files without words are not mentioned. Nothing is approved by the program.
  Up to 8 approved pictures or clips are also offered when their own words (a phrase of several words, or two different single words of at least four letters; add Croatian ones with `python -m asset_hunt words`) are said in the video;
  the editor decides whether one fits. A file approved after the stage was finished is seen only when `asset_acquisition` is reopened.
- `preferences=<folder>` applies what the creator said about earlier videos (`creator_preferences`): pauses, music, titles, captions, length of shorts and more. The report names each changed
  setting and the feedback behind it. A value set for the project itself, such as `captions=false`, always wins. New feedback plans the edit again at the next run. The report also says which feedback was not used and why.

## People in the picture

A short keeps the part of the picture where something moves. `people_model=<file>` finds visible faces instead and falls back to movement where there is none. The file is optional, is not in the
repository and is never downloaded: `orchestrator/subject_detection/README.md` names it (YuNet, 230 KB, MIT licence, checked by its checksum) and the two Python packages it needs. When any of this is missing, or the
detector fails, the report says so and the shorts are made from movement. `analysis/framing.json` holds how many ranges each way answered. Nobody is identified. Whether to install the model is a decision for Lukas.

## Cost

Every run writes the work it did into `costs/ledger.jsonl`. Without `prices=<file>` (`orchestrator/costs/README.md`) no amount is known, and the report says that; unknown is never shown as zero.

## Pictures from outside

`external_assets=true` lets the asset stage search Wikimedia Commons with the topic words of a need; put names that must not leave the computer into `private_terms`. A downloaded file stays in quarantine and out of the video. `assets/need_outcomes.json` holds a form for it: a named person confirms the licence, the file is given as `asset_attestations=<file>`, and the asset stage is reopened. Without this setting nothing is searched outside. A `research_topic` is sent to the research services; without a topic nothing is.

## Settings

`Projects/<slug>/production.json`, changed with `production set <slug> key=value`. Unknown keys and wrong types are refused. The full list with defaults is `ProductionConfig` in `orchestrator/production/config.py`.

After a setting is changed, the next run reopens the earliest finished stage that reads it (also when a transcript, annotations or attestation file has new content; a change inside a model, a DNA store or an asset library is not noticed), and everything after it is done again. `production_used.json` holds the values each stage was done with.

## Limits

- Quality control checks what can be measured. Whether the story, the jokes and the promise work needs a person watching.
- Creator DNA is read when `dna_store` is set, and never updated by the pipeline. Learning needs the creator's review.
- Speech recognition cuts segments at uncertain places and drops repetitions; captions and restart detection inherit that. Croatian recognition quality is unknown.
- With the `local` backend the final sound is levelled to -14 LUFS (a Resolve export is not levelled), an implementer default; the loudness target is still open (`EDITING_ENGINE.md`).
- One run at a time per project. Stages run one after another.
