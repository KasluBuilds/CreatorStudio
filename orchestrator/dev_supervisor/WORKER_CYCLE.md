# The worker cycle driver (T-DEV-079)

`orchestrate.py` runs several tasks at once and takes each one from selection to a merged and closed record. Status: **IMPLEMENTED**, demonstrated offline with deterministic workers; **NOT DEMONSTRATED** with a provider, a language model or GitHub.

## What it does

`Orchestrator.step()` is one pass. Every task in progress moves by at most one stage, then free worker slots are filled, highest `priority` first (an optional whole number in the task record, default 0; equal priorities go in registry order).

| Stage | What happens | Existing part used |
|---|---|---|
| ACTIVATING | wait until the task is ACTIVE in the registry on `origin/main` | registry-only pull request, by a person or Main |
| LAUNCH | create the worktree, choose a route, pass the gate, start the worker | `model_allocation`, `dispatch_routing`, `lifecycle` |
| RUNNING | watch the process, read how it ended | `lifecycle` |
| CHECK | everything committed, only owned paths changed, `origin/main` merged in | git |
| TEST | run the task's own test requirements for this head and diff | `worker_tests`, `testreq` |
| PUBLISH | push the branch, open the pull request | `intake` |
| REVIEW | independent review bound to the exact diff hash; the author is never accepted | `review` |
| MERGE | ask the gate; approved tasks go one after another | `integrate` (the only way to merge) |
| CLOSING | wait until the task is COMPLETED in the registry | registry-only pull request |
| DONE, BLOCKED | finished, or a person decides; the reason is recorded | |

A task is not started while an owned path overlaps a path of a task that is not merged yet (a folder contains its files), while a dependency is not COMPLETED, while another task holds an exclusive resource it needs, or while `task_select` has any other reason against it. A BLOCKED task keeps its paths, because its work is unmerged.

The state is the document `orchestrate` in the Supervisor's state directory, written before each next action. A new process continues from it: it marks vanished workers LOST, takes over the result of a worker that finished unobserved, and does not merge again what git shows as merged.

Every launch has its own session id, saved in the worker registry before the process starts, and the state document lists the ones the driver has judged. A launch that is not in that list is judged first, whatever the driver was doing when it died, so a worker is not started a second time. Before LAUNCH, CHECK, PUBLISH, REVIEW and MERGE act, the driver asks git whether `origin/main` already contains the task's work; if someone else merged it, the task goes to CLOSING. An earlier pull request of the same branch does not count: `start` in the state is what `origin/main` had of the branch before the first worker, and only a commit of the branch after it, or the head CHECK fixed, is the task's work. An entry without `start` (older driver) is BLOCKED with the question instead. A squash merge is not recognised (`integrate` makes merge commits).

## Limits

| Setting | Config key | Environment variable (wins) | Default | Range |
|---|---|---|---|---|
| Workers at once | `max_workers` | `CREATORSTUDIO_MAX_WORKERS` | 2 | 1 to 4 |
| Workers on one provider route | `max_workers_per_route` | `CREATORSTUDIO_MAX_WORKERS_PER_ROUTE` | 2 | 1 to 4 |

A value outside the range is refused, not clamped. The limits hold for `assign`, `restart` and the driver, because all three use `decide_worker_dispatch`. An older checkout refuses the two config keys: use the variables while one still reads the same file.

## Failures

Each kind is counted per task (`RETRIES` in the code). Waits start at 15 s (60 s for 429 and 503) and double up to 900 s; a `retry-after` is never shortened.

| Kind | Retries | Then |
|---|---|---|
| HTTP 429, HTTP 503 | 2 each | another verified zero-cost implementation route of at least the same capability, recorded as `fallback`; without one BLOCKED |
| other HTTP 5xx, provider unreachable or no answer in time (counted with 503 as `unavailable`), answer that cannot be used (`invalid_answer`) | 2 each | as above |
| dead process, interrupted session, launch error | 2 each | BLOCKED |
| timeout, context exhausted (new session, same worktree), no sign of life, missing worker record, other worker error | 1 each | BLOCKED |
| incomplete commit, failed tests, rejected review | 2 each, with the findings in the prompt | BLOCKED |
| files outside the owned paths, merge conflict with main | 1 each | BLOCKED |
| error of the driver itself (network, git) | 3 in a row; a pass without an error resets the count | BLOCKED |
| gate refusal | 3; 10 when only the base moved | BLOCKED |
| duplicate assignment | the recorded worker of the same task is adopted | another task's worktree, or another branch: BLOCKED |
| driver stopped during a launch | none: the launch may have happened. A run whose log ends with a result is judged by it | without a result BLOCKED; the worker slot stays taken until `--unblock` |

The lifecycle's own restart budget (3) also applies. Uncommitted work is never stashed, reset or deleted: it stays in the task's worktree and `kept_work` in the state document names the folder and files. A process that another driver process started is never signalled.

## How to run it

From `orchestrator/`:

```powershell
python -B -m dev_supervisor orchestrate            # dry run: what would happen next and why; writes nothing
python -B -m dev_supervisor orchestrate --yes      # run the loop (also handles queued assign, restart and retire requests)
python -B -m dev_supervisor orchestrate --yes --unblock T-ABC-001 --reason "why it may be tried again"
```

`--yes` starts real workers and merges through `integrate`. It needs the same gateway environment as `start` (`WORKER_DISPATCH.md`) and takes the same lock, so stop `start` first. Selection reads `ACTIVE_TASKS.json` of the configured checkout: keep that checkout on a current `main`. The driver never edits the registry; it waits in ACTIVATING and CLOSING for the registry-only pull requests. It never posts a review; it waits in REVIEW for a `dev-review` marker of an independent reviewer.

The Orbit snapshot has a section `orchestration`: active workers, queue, waiting reasons, reviews, recovery attempts, last successful cycle and `data_state` (`live`, `stale`, `simulated` or `unavailable`). Only the production ports write `live`.

## What is demonstrated, and with what

`tests/test_dev_orchestrate.py`, in a disposable repository (bare origin, worktrees). **The workers and the reviewer are deterministic Python scripts, not models**; the 429 and 503 are simulated texts in their logs; the routes are entries of a temporary registry. Real are the processes, git, the production test runner with its sealed evidence, and the merge commits. Judged from git history and the state document:

- two workers at once; a third task held back by a path conflict and a fourth by a dependency, both started later from the merge they waited for;
- a killed worker restarted, with its half-written file still there; a wait of at least the `retry-after`; a change of route after repeated 503;
- failing tests and a rejected review, each corrected by a second worker that got the findings;
- a merge refused because main had moved, then new tests and a real merge; every merged head has its own test evidence and an approval of its exact diff;
- the driver replaced while a worker ran, and work going on until the queue is empty.

The other failure paths run with a launcher and test scanner that start no process.

### Trial on a copy of this repository (T-DEV-080)

```powershell
python -B -m dev_supervisor.trial            # about 2 to 4 minutes; no provider, no network
```

`trial.py` copies the committed state into a temporary folder: a bare repository as the server and a checkout that knows no other remote and may use no git protocol but local files. Three small tasks with tests, two of them on a real module, go through the production driver with the **production ports**: `live_ports`, `intake`, all nine gates of `integrate`, `worker_tests` and the registry rules. The trial's own incidents: a provider that answers 503 until the route changes, a worker killed in the middle, work that fails its tests, a rejected review. It ends with three merge commits and three COMPLETED records in the copy, and it asks the canonical repository for those commits (none may be there).

**Scripted in it:** the workers, the reviewer, the registry records, the answers of `gh` (its check "validate" runs only the registry and handoff checks), the provider, the reading of free memory; waiting times are skipped. The record therefore says `simulated`.

`--workers live --state-dir DIR` uses real worker sessions on the verified zero-cost routes of that state directory instead, in the same copy. **It has never been run**: a person starts it, with the gateway environment of `start`.

**Not demonstrated:** a live provider or gateway; how a real worker session words a 429, a 503 or an exhausted context (the patterns follow the recorded `API Error: 503` and are otherwise assumptions); the production ports against GitHub itself (the trial answers `gh` locally); a review by a model; two real workers within the memory of this machine.
