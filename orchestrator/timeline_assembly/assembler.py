"""`assemble` and `render_timeline`: run the prepared steps through the executor, stop at the first doubt, and judge
the result by reading the timeline back.

Status values:
* "refused": a gate stopped the call before any change (bad plan, other plan's state directory, wrong project, ...).
* "failed": an operation did not succeed and its effect is known. Fix the cause and call again: finished steps are
  not sent again.
* "blocked_uncertain": an operation may or may not have reached Resolve. A person inspects and records the answer.
* "differs": the timeline is not what the plan (or the journal of the finished steps) says.
* "assembled" / "rendered": every step finished AND the readback / the file check found no difference.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Optional, Sequence

from edit_plan import plan_hash
from resolve_executor import operations as ops
from resolve_executor.adapter import ResolveAdapter
from resolve_executor.errors import AdapterError, FailureClass
from resolve_executor.executor import Executor, OperationResult, Outcome
from resolve_executor.probe import Prober, ffprobe
from resolve_executor.render import output_path

from . import state
from .prepare import Prepared, prepare, problem, title_timeline
from .readback import READBACK_LIMITS, Difference, ReadbackError, read_back


@dataclass(frozen=True)
class AssemblyResult:
    ok: bool
    status: str
    plan_hash: Optional[str]
    operations: tuple[dict[str, Any], ...] = ()     # what this call asked for and what became of it
    differences: tuple[Difference, ...] = ()
    problems: tuple[dict[str, Any], ...] = ()       # {"code", "item", "message"}: why it is not ok
    notices: tuple[dict[str, Any], ...] = ()        # same shape: true, worth reading, not blocking
    uncertain: tuple[dict[str, Any], ...] = ()      # what to inspect and the call that records the answer
    readback_done: bool = False                     # the complete plan was compared in this call

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "status": self.status, "plan_hash": self.plan_hash,
                "operations": [dict(o) for o in self.operations],
                "differences": [d.to_dict() for d in self.differences], "problems": [dict(p) for p in self.problems],
                "notices": [dict(n) for n in self.notices], "uncertain": [dict(u) for u in self.uncertain],
                "readback_done": self.readback_done, "readback_cannot_see": list(READBACK_LIMITS)}


@dataclass(frozen=True)
class TimelineRenderResult:
    ok: bool
    status: str
    plan_hash: Optional[str]
    outputs: tuple[dict[str, Any], ...] = ()        # {"target", "path", "outcome", "message", "verification"}
    differences: tuple[Difference, ...] = ()
    problems: tuple[dict[str, Any], ...] = ()
    uncertain: tuple[dict[str, Any], ...] = ()
    notices: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "status": self.status, "plan_hash": self.plan_hash,
                "outputs": [dict(o) for o in self.outputs], "differences": [d.to_dict() for d in self.differences],
                "problems": [dict(p) for p in self.problems], "uncertain": [dict(u) for u in self.uncertain],
                "notices": [dict(n) for n in self.notices]}


class _Stop(Exception):
    """Ends a run with a status that is not success."""

    def __init__(self, status: str, problems: Sequence[dict[str, Any]], differences: Sequence[Difference] = (),
                 uncertain: Sequence[dict[str, Any]] = ()) -> None:
        super().__init__(status)
        self.status, self.problems = status, tuple(problems)
        self.differences, self.uncertain = tuple(differences), tuple(uncertain)


class _Session:
    """One open state directory plus its executor. Construction refuses a directory of another plan or project."""

    def __init__(self, prep: Prepared, adapter: ResolveAdapter, state_dir: str, sleep: Callable[[float], None],
                 prober: Prober = ffprobe) -> None:
        self.prep = prep
        self.dir = os.path.abspath(state_dir)
        self.unread: set[str] = set()
        try:
            state.check_location(self.dir, prep.policy.allowed_media_roots)
            self.bound = state.check_binding(self.dir, prep.plan_hash, prep.project_name)
            self.journal = state.open_journal(self.dir)
        except state.StateError as exc:
            raise _Stop("refused", [problem(exc.code, exc.message)]) from exc
        self.ex = Executor(adapter, prep.policy, self.journal, expected_project=prep.project_name, prober=prober,
                           sleep=sleep)
        self.done = {s.key for s in prep.steps if self.journal.state_of(s.key)["state"] == "done"}

    def stop_if_uncertain(self) -> None:
        found = state.describe_uncertain(self.journal, self.dir)
        if found:
            raise _Stop("blocked_uncertain",
                        [problem("OPERATION_UNCERTAIN", f"{u['kind']} {u['key']} started and has no recorded result. "
                                 f"{u['inspect']} Then call {u['record_with']} and run again") for u in found],
                        uncertain=found)

    def compare(self, done: Any, code: str, message: str) -> None:
        try:
            found = read_back(self.ex, self.prep, done, self.unread)
        except ReadbackError as exc:
            raise _Stop("failed", [problem("READBACK_FAILED", f"the timeline could not be read back: {exc}")]) from exc
        if found:
            raise _Stop("differs", [problem(code, message)], found)

    def notices(self) -> tuple[dict[str, Any], ...]:
        return self.prep.notices + tuple(problem("AUDIO_START_UNREADABLE", "Resolve returned no source start for the "
                                                 "sound of this segment; it was not compared", item)
                                         for item in sorted(self.unread))

    def write_error(self, exc: OSError) -> _Stop:
        """The journal could not be written. If an operation was sent and has no result, a person must look."""
        try:
            self.stop_if_uncertain()
        except _Stop as stop:
            return stop
        return _Stop("failed", [problem("STATE_WRITE_FAILED", "the state directory could not be written "
                                        f"({type(exc).__name__}: {exc})")])

    def stop_unless_ok(self, r: OperationResult, item: str) -> None:
        if r.outcome is Outcome.UNCERTAIN or r.failure is FailureClass.UNCERTAIN_PREVIOUS_ATTEMPT:
            self.stop_if_uncertain()
        if not r.ok:
            raise _Stop("failed", [problem(f"OPERATION_{r.outcome.value}",
                                           f"{r.kind}: {r.message}. {r.recovery or ''}".strip(), item)])


def _row(group: str, item: str, op: ops.Operation, r: OperationResult) -> dict[str, Any]:
    return {"group": group, "item": item, "key": op.idempotency_key, "kind": op.KIND, "outcome": r.outcome.value,
            "attempts": r.attempts, "failure": r.failure.value if r.failure else None, "message": r.message,
            "recovery": r.recovery}


def assemble(plan: Any, adapter: ResolveAdapter, *, project_name: str, state_dir: str, media_roots: Sequence[str],
             output_roots: Sequence[str] = (), transcript: Optional[Mapping[str, Any]] = None,
             create_project: bool = False, sleep: Callable[[float], None] = time.sleep) -> AssemblyResult:
    """Build the plan's timeline in the open project `project_name` and prove by readback that it equals the plan.

    Call it again with the same arguments after an interruption: finished operations are not sent again. The timeline
    must not exist yet, except when this `state_dir` created it. `create_project=True` first creates the project (and
    is refused by the executor when the name exists)."""
    prep, problems = prepare(plan, project_name=project_name, media_roots=media_roots, output_roots=output_roots,
                             transcript=transcript, create_project=create_project)
    rows: list[dict[str, Any]] = []

    def work(s: _Session) -> None:
        _build(s, rows)

    if prep is None:
        result = AssemblyResult(False, "refused", None, problems=tuple(problems))
    else:
        session, stop = _guarded(prep, adapter, state_dir, sleep, ffprobe, work)
        notices = session.notices() if session else prep.notices
        if stop is None:
            result = AssemblyResult(True, "assembled", prep.plan_hash, tuple(rows), notices=notices, readback_done=True)
        else:
            result = AssemblyResult(False, stop.status, prep.plan_hash, tuple(rows), stop.differences, stop.problems,
                                    notices, stop.uncertain)
    return _record("assemble", result, plan, project_name, state_dir, media_roots)


def _guarded(prep: Prepared, adapter: ResolveAdapter, state_dir: str, sleep: Callable[[float], None], prober: Prober,
             work: Callable[[_Session], None]) -> tuple[Optional[_Session], Optional[_Stop]]:
    """Open the state directory and do the work: (session, None) on success, else why it stopped."""
    session: Optional[_Session] = None
    try:
        session = _Session(prep, adapter, state_dir, sleep, prober)
        work(session)
        return session, None
    except _Stop as stop:
        return session, stop
    except OSError as exc:
        if session is None:
            return None, _Stop("refused", [problem("STATE_UNREADABLE", f"the state directory cannot be used ({exc})")])
        return session, session.write_error(exc)


def _record(call: str, result: Any, plan: Any, project_name: str, state_dir: str, media_roots: Sequence[str]) -> Any:
    """Write the result as the directory's last report, unless the directory is not this plan's."""
    folder = os.path.abspath(state_dir)
    try:
        state.check_location(folder, media_roots)
        if not state.check_binding(folder, plan_hash(plan), project_name):
            return result
    except (state.StateError, AttributeError, TypeError, ValueError):       # another plan's directory, or no plan at all
        return result
    try:
        state.write_json(os.path.join(folder, state.REPORT_FILE), {"call": call, **result.to_dict()})
        return result
    except OSError as exc:
        return replace(result, notices=result.notices + (
            problem("REPORT_NOT_WRITTEN", f"{state.REPORT_FILE} still holds an older result ({type(exc).__name__}: {exc})"),))


def _build(s: _Session, rows: list[dict[str, Any]]) -> None:
    prep, name = s.prep, s.prep.plan.timeline.name
    s.stop_if_uncertain()

    creates_project = any(x.group == "project" and x.key not in s.done for x in prep.steps)
    if not creates_project:
        r = s.ex.execute(ops.InspectProject("preflight:project"))
        if not r.ok:
            code = "PROJECT_NOT_OPEN" if r.failure is FailureClass.IDENTITY_MISMATCH else "PREFLIGHT_READ_FAILED"
            raise _Stop("refused", [problem(code, f"{r.message}. {r.recovery}", "project")])
        titles = {title_timeline(x.op): x.key for x in prep.steps if isinstance(x.op, ops.PlaceTitle)}
        present = [t for t in titles if t in r.evidence["timelines"]]
        if f"{prep.prefix}:tl:create" in s.done:
            s.compare(s.done, "RESUME_STATE_DIFFERS",
                      "the timeline is not what the finished operations left behind (edited by hand, or the project was "
                      "not saved); nothing was sent. Repair the listed items by hand, save the project and run again. "
                      f"Or start over with a new state directory: first delete by hand the timeline {name!r} and the "
                      f"nested title timelines of this plan (now: {', '.join(map(repr, present)) or 'none'})")
        elif name in r.evidence["timelines"]:
            raise _Stop("refused", [problem("TIMELINE_EXISTS", f"timeline {name!r} exists and this state directory has "
                                            "no record of completing it; it is not touched. Rename one of them, or "
                                            "delete it by hand if it is a leftover of a failed attempt", "timeline")])
        leftover = [t for t in present if titles[t] not in s.done]
        if leftover:
            raise _Stop("refused", [problem(
                "TITLE_TIMELINE_LEFTOVER", "nested title timelines of an earlier attempt at this plan are still in the "
                f"project, and Resolve titles are not built over them: {', '.join(map(repr, leftover))}. Delete them by "
                "hand in the media pool, save the project and run again with the same state directory", "titles")])
    if not s.bound:
        state.bind(s.dir, prep.plan_hash, prep.project_name, name)
        s.bound = True

    for step in prep.steps:
        r = s.ex.execute(step.op)
        rows.append(_row(step.group, step.item, step.op, r))
        try:
            s.stop_unless_ok(r, step.item)
        except _Stop as stop:
            if stop.status == "failed" and isinstance(step.op, ops.PlaceTitle):
                stop.problems += (problem("TITLE_TIMELINE_LEFTOVER", "before running again, delete the nested timeline "
                                          f"{title_timeline(step.op)!r} by hand in the media pool if it exists", step.item),)
            raise
        s.done.add(step.key)
        if isinstance(step.op, ops.SaveProject):          # the last step of its group
            _checkpoint(s, step.group, name)
            if step.group == "media" and r.outcome is Outcome.SUCCEEDED:      # on resume the check above covered it
                # Before the first cut is placed: a file whose rate is not the plan's would move everything.
                s.compare(s.done, "MEDIA_DIFFERS", "Resolve reads the timeline or the media differently from the plan; "
                                                   "no segment was placed")
    s.compare(s.done, "TIMELINE_DIFFERS", "the finished timeline is not equal to the plan; see differences")


def _checkpoint(s: _Session, group: str, timeline: str) -> None:
    """A snapshot of the timeline after a group, once. The project itself was just saved by the group's last step."""
    if any(r.get("event") == "checkpoint" and str(r.get("label", "")).split(".")[0] == group
           for r in s.journal.records()):
        return
    for attempt in range(10):
        try:
            s.ex.checkpoint(group if attempt == 0 else f"{group}.{attempt}", timeline, save=False)
            return
        except FileExistsError:
            continue            # an interrupted call wrote the file but not its journal record; keep both
        except AdapterError as exc:
            raise _Stop("failed", [problem("CHECKPOINT_FAILED", f"{exc.message}. {exc.recovery}", group)]) from exc
    raise _Stop("failed", [problem("CHECKPOINT_FAILED", "too many leftover checkpoint files", group)])


def render_timeline(plan: Any, adapter: ResolveAdapter, *, project_name: str, state_dir: str,
                    media_roots: Sequence[str], output_roots: Sequence[str],
                    transcript: Optional[Mapping[str, Any]] = None, timeout_seconds: int = 3600,
                    prober: Prober = ffprobe, sleep: Callable[[float], None] = time.sleep) -> TimelineRenderResult:
    """Render the plan's exports from the assembled timeline. The timeline is compared with the plan again first; each
    file is checked by the executor (codec, size, rate, exact frame count, audio). Nothing is ever overwritten: an
    export that finished before is only checked again. The first export that fails ends the call."""
    prep, problems = prepare(plan, project_name=project_name, media_roots=media_roots, output_roots=output_roots,
                             transcript=transcript)
    outputs: list[dict[str, Any]] = []

    def work(s: _Session) -> None:
        if not prep.renders:
            raise _Stop("refused", [problem("NO_EXPORTS", "the plan has no export targets")])
        s.stop_if_uncertain()
        if not s.done.issuperset(x.key for x in prep.steps):
            raise _Stop("refused", [problem("NOT_ASSEMBLED", "this state directory has no complete assembly of the plan; "
                                                             "call assemble first")])
        s.compare(s.done, "TIMELINE_DIFFERS", "the timeline is no longer equal to the plan; nothing was rendered")
        for step in prep.renders:
            _render(s, step, timeout_seconds, outputs)

    if prep is None:
        result = TimelineRenderResult(False, "refused", None, problems=tuple(problems))
    else:
        session, stop = _guarded(prep, adapter, state_dir, sleep, prober, work)
        notices = session.notices() if session else prep.notices
        if stop is None:
            result = TimelineRenderResult(True, "rendered", prep.plan_hash, tuple(outputs), notices=notices)
        else:
            result = TimelineRenderResult(False, stop.status, prep.plan_hash, tuple(outputs), stop.differences,
                                          stop.problems, stop.uncertain, notices)
    return _record("render_timeline", result, plan, project_name, state_dir, media_roots)


def _render(s: _Session, step: Any, timeout_seconds: int, outputs: list[dict[str, Any]]) -> None:
    op = replace(step.op, spec=replace(step.op.spec, timeout_seconds=timeout_seconds))
    path = output_path(op.spec)
    r = s.ex.execute(op)
    verification = r.evidence.get("verification")
    outcome = r.outcome.value
    if r.outcome is Outcome.ALREADY_DONE:
        r = s.ex.execute(ops.VerifyExport("verify:export", path=path, expect={
            "video": True, "video_codec": op.spec.codec, "width": op.spec.width, "height": op.spec.height,
            "frame_rate": str(s.prep.rate), "frames": s.prep.total_frames, "audio": True}))
        verification = r.evidence
    outputs.append({"target": step.item, "path": path, "outcome": outcome, "message": r.message,
                    "verification": verification})
    s.stop_unless_ok(r, step.item)
