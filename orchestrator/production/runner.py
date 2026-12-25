"""Runs a project's stages in order and records every step through `creator_state`.

The runner owns no state of its own: which stage is next, what is finished and what is damaged comes from `creator_state` each
time, so a run can stop anywhere (crash, missing input, failed check) and the next run continues from the recorded facts.
A finished stage is redone only when a setting it reads was changed (changes.py); a changed output, a changed original or an unconfirmed destructive operation stops it.
"""
from __future__ import annotations

import traceback
from dataclasses import dataclass, field

from creator_state import recovery, schema
from creator_state.project import Project, StateError, UncertainOperationError

from . import changes, stages
from .config import load as load_config
from .context import Context, Services, StageResult
from .errors import ConfigError, NeedsInput, StageFailed
from .lock import AlreadyRunning, LockUnavailable, RunLock

RUN_LOCK = ".production.lock"


@dataclass
class RunResult:
    status: str                                  # "completed" | "needs_input" | "failed" | "stopped"
    stage: str | None = None                     # where it stopped
    code: str | None = None
    message: str = ""
    how: str = ""                                # the exact next step for a person
    details: list = field(default_factory=list)
    completed: list = field(default_factory=list)   # stages finished (or skipped) by THIS run, in order

    def to_dict(self) -> dict:
        return dict(vars(self))


def _blocked_by_state(project: Project) -> RunResult | None:
    """Refuse to build on a project whose recorded facts no longer match the files."""
    report = recovery.analyze(project, deep=True)
    resume = report["resume"]
    if resume and resume["blocking"]:
        crit = [f for f in report["findings"] if f["severity"] == "critical"]
        return RunResult("needs_input", resume["stage"], crit[0]["code"] if crit else resume["action"].upper(), resume["reason"],
                         f"python -m creator_state resume {project.dir.name}", [f["message"] for f in crit])
    if not report["state_ok"]:
        return RunResult("failed", None, "STATE_UNUSABLE", report["findings"][0]["message"],
                         f"python -m creator_state recover {project.dir.name}")
    return None


def _close_abandoned(project: Project, stage: str) -> None:
    """Operations a crashed run left open. Everything the pipeline journals is repeatable except those marked destructive,
    and `start_stage` has already refused to continue past an open destructive one."""
    for op_id, op in project.load_state()["stages"][stage]["operations"].items():
        if op["status"] == schema.OP_STARTED and not op["destructive"]:
            project.fail_operation(stage, op_id, "interrupted before finishing; superseded by a resumed run")


def _record_success(project: Project, stage: str, res: StageResult) -> None:
    if res.skipped:
        project.skip_stage(stage, res.summary)
    else:
        project.complete_stage(stage, res.outputs, res.summary)
    for e in project.load_state()["errors"]:
        if e["stage"] == stage and e["kind"] == "stage_failed" and not e["resolved"]:
            project.resolve_error(e["id"], f"stage later {'skipped' if res.skipped else 'completed'}: {res.summary}"[:400])


def run(project: Project, *, services: Services | None = None, until: str | None = None) -> RunResult:
    """Continue the project as far as it goes. `until`: stop after this stage. Never raises for a bad project or stage."""
    if until is not None and until not in schema.STAGE_IDS:
        raise ValueError(f"unknown stage {until!r}")
    try:
        with RunLock(project.dir / RUN_LOCK) as lock:
            if lock.crashed:
                project.log.event("production.after_crash", "the run before this one ended without finishing; continuing from the recorded state", "WARN")
            return _run(project, services or Services(), until)
    except AlreadyRunning:
        return RunResult("needs_input", None, "ALREADY_RUNNING", "another production run is working on this project",
                         "wait until it is finished, or stop it in its own window")
    except LockUnavailable as exc:
        return RunResult("needs_input", None, "PROJECT_NOT_WRITABLE", str(exc), "make the project folder writable, then run again")


def _run(project: Project, services: Services, until: str | None) -> RunResult:
    done: list[str] = []

    def stop(status, stage, code, message, how="", details=()) -> RunResult:
        return RunResult(status, stage, code, message, how, list(details), done)

    blocked = _blocked_by_state(project)
    if blocked:
        return blocked
    try:
        cfg = load_config(project.dir)
    except ConfigError as exc:
        return stop("needs_input", None, "CONFIG_INVALID", str(exc), "correct production.json")
    try:
        changes.reopen_changed(project, cfg)
        changes.set_aside(project)
    except ConfigError as exc:
        return stop("needs_input", None, "USED_SETTINGS_DAMAGED", str(exc), f"delete {changes.USED} in the project folder, then reopen every finished stage whose settings you changed: "
                    f"python -B -m creator_state reopen-stage {project.dir.name} <stage> \"<reason>\"")
    except OSError as exc:
        return stop("needs_input", None, "DELIVERABLE_IN_USE", f"an outdated deliverable could not be moved aside: {exc}",
                    "close the program that has the file open and run again")
    while (stage := schema.first_unfinished(project.load_state())) is not None:
        if until and schema.STAGE_IDS.index(stage) > schema.STAGE_IDS.index(until):
            return stop("stopped", until, None, f"{until} is already finished")
        try:
            project.start_stage(stage)
        except UncertainOperationError as exc:
            return stop("needs_input", stage, "UNCERTAIN_OPERATION", str(exc),
                        f"inspect the real result, then: python -m creator_state resolve-op {project.dir.name} {stage} "
                        "<op_id> --applied yes|no --note \"what you checked\"")
        _close_abandoned(project, stage)
        try:
            changes.remember(project, cfg, stage)
            res = stages.HANDLERS[stage](Context(project, cfg, services, stage))
            _record_success(project, stage, res)
        except NeedsInput as exc:
            project.fail_stage(stage, f"needs input: {exc}. Next: {exc.how}")
            return stop("needs_input", stage, exc.code, exc.message, exc.how)
        except StageFailed as exc:
            project.fail_stage(stage, str(exc))
            return stop("failed", stage, exc.code, exc.message, details=exc.details)
        except UncertainOperationError as exc:      # stays open on purpose: only a person may settle it
            return stop("needs_input", stage, "UNCERTAIN_OPERATION", str(exc), "inspect the real result, then resolve-op")
        except Exception as exc:  # noqa: BLE001 - recorded and reported, never swallowed
            text = f"{type(exc).__name__}: {exc}"
            project.log.event("production.exception", traceback.format_exc(limit=8), "ERROR", stage=stage)
            try:
                project.fail_stage(stage, text)
            except StateError:
                pass    # the state layer itself refused; the event above holds the reason
            code = getattr(exc, "code", None)       # the packages' own coded errors keep their code
            return stop("failed", stage, code if isinstance(code, str) else "UNEXPECTED_ERROR", text,
                        "see logs/ in the project folder")
        except KeyboardInterrupt:
            project.fail_stage(stage, "interrupted by the operator")
            raise
        done.append(stage)
        if stage == until:
            return stop("stopped", stage, None, f"stopped after {stage} as requested")
    return stop("completed", None, None, "every stage is completed or skipped")
