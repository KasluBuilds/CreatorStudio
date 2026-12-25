# jobs

Shows what every production job is doing, from the recorded state in `Projects/`. Status: **implemented, unit-tested on projects made in temporary folders; NOT TESTED beside a real production run.**

```
python -B -m jobs list
python -B -m jobs show my-video
python -B -m jobs snapshot --out C:\somewhere\jobs.json --watch 10      (until Ctrl+C; the dashboard's tab Productions reads this file)
```

`--prices FILE` before the command adds cost estimates (price list of the package `costs`).

| Status | Means |
|---|---|
| running | a run lock exists and the process that made it is alive |
| waiting for a person | a recorded question, a destructive step nobody confirmed, a finished result that is missing or changed, or a job that stopped between two stages |
| failed | the newest attempt of a stage failed and asked nothing |
| interrupted | a stage was started and never finished, and no run holds the project (crash, or somebody works by hand without `production`) |
| damaged | the state cannot be read; the reason and the recovery command are given |
| not started, completed | as recorded |

Rules:

- Nothing in a project is written, locked or refreshed. The one file written is `--out`, which may not lie in `Projects/` or `Incoming/`.
- Progress counts finished stages. It says nothing about time.
- A run lock that a crash left behind blocks nothing (`production/lock.py`): the job is interrupted, and the next step is to start the run again.
- Folders outside the project are cut from every text. Quoted speech in logs, warnings and errors is replaced by `"(left out)"`; only a question keeps its own words.
- Changed results are noticed by size. `python -m creator_state check <slug>` compares the content.
- Files are read so that a running production is not disturbed (`files.py` says how and why).

Limits: a run on another computer cannot be recognised as alive; warnings come from the last megabyte of the event log; an original on a network drive that is switched off makes the snapshot slow.
