"""Worker cycle driver (T-DEV-079): several tasks at once, each from selection to a merged and closed record.

    orch = Orchestrator(root, supervisor, ports, limits=(2, 2)); orch.step()      # call again and again
    Orchestrator(root, None, None, store=store).plan()                            # read-only: what step() would do and why

``step()`` is one pass: every task in progress moves by at most one stage, then free worker slots are filled. All decisions
come from recorded facts (the task registry, the worker registry, git, the test evidence, the state document
``orchestrate``), and every stage change is written before the next one starts, so a new process continues where the old
one stopped. Existing parts do the work: ``task_select`` (which task), ``dispatch_routing`` (may a worker start),
``lifecycle`` (processes), ``worker_tests``/``testreq`` (tests bound to head and diff), ``intake`` (pull request),
``integrate`` (the merge gates). This module only connects them; it has no merge command of its own.

Stages: ACTIVATING -> LAUNCH -> RUNNING -> CHECK -> TEST -> PUBLISH -> REVIEW -> MERGE -> CLOSING -> DONE, or BLOCKED with a
reason. A failure goes back to LAUNCH a bounded number of times (``RETRIES``), then to another verified route of at least the
same capability (failures of the provider only) or to BLOCKED. Uncommitted work is never deleted: it stays in the task's worktree and the
entry records where. See WORKER_CYCLE.md. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import (cycle, dispatch_routing, integrate, intake, memory_guard, model_allocation, review, task_select, testreq,
               worker_spawner, worker_tests)
from governance import tasks as gov_tasks
from .lifecycle import BackoffActive, Supervisor, WorkerBlocked
from .state_store import StateStore, parse_iso, scrub, utc_iso
from .workers import DuplicateWorkerError, Worker, WorkerRegistry, WorkerStatus

__all__ = ["Orchestrator", "Ports", "RETRIES", "DOC", "classify_failure", "live_ports"]

DOC = "orchestrate"
SCHEMA = 1
LIVE, SIMULATED = "live", "simulated"
FINISHED = ("DONE", "BLOCKED")
WORKER_STAGES = ("ACTIVATING", "LAUNCH", "RUNNING")
KEEP = 50                                  # recovery and review records kept in the state document

# How often one task may be retried for one kind of failure before it falls back to another route or is BLOCKED.
RETRIES = {"rate_limited": 2, "unavailable": 2, "invalid_answer": 2, "timeout": 1, "dead_process": 2, "interrupted": 2, "context_exhausted": 1,
           "stale": 1, "stale_record": 1, "launch_error": 2, "worker_error": 1, "incomplete_commit": 2, "scope": 1,
           "merge_conflict": 1, "tests_failed": 2, "review_rejected": 2, "review_invalid": 2, "publish_failed": 3,
           "merge_refused": 3, "base_moved": 10, "driver_error": 3}
WAIT_S = {"rate_limited": 60.0, "unavailable": 60.0}
DEFAULT_WAIT_S = 15.0
MAX_WAIT_S = 900.0
SELECT_EVERY_S = 10.0
ROUTE_FAILURES = ("rate_limited", "unavailable", "invalid_answer")

NEXT = {"ACTIVATING": "wait until the task is ACTIVE in the registry", "LAUNCH": "start a worker",
        "RUNNING": "watch the worker", "CHECK": "check commit, scope and base", "TEST": "run the task's test requirements",
        "PUBLISH": "publish the branch", "REVIEW": "get an independent review of the exact diff",
        "MERGE": "ask the merge gate", "CLOSING": "record the task as COMPLETED", "DONE": "nothing", "BLOCKED": "a person decides"}


# ------------------------------------------------------------------ worker result and failure kinds

def log_facts(stdout: str, stderr: str) -> Dict[str, Any]:
    """What a stream-json worker log states: the last ``result`` record and the text of errors only. A worker that merely
    talks about a 429 is not a rate limit, so ordinary messages are ignored."""
    result, errors = None, [stderr]
    for line in stdout.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("type") == "result":
            ok = rec.get("is_error") is False and str(rec.get("subtype") or "success") == "success"
            result = "success" if ok else "error"
            errors = [stderr] if ok else [stderr, json.dumps(rec)]
    text = "\n".join(errors)
    m = re.search(r"retry[-_ ]after\W{0,6}(\d{1,6})\b", text, re.I)
    return {"result": result, "errors": text, "retry_after": int(m.group(1)) if m else None}


def classify_failure(w: Worker, facts: Mapping[str, Any]) -> Tuple[str, str]:
    """(kind, detail) of a worker that did not finish its work."""
    text, last = str(facts["errors"]), (w.failures[-1] if w.failures else "")
    if w.status == WorkerStatus.LOST and "launch outcome unknown" in w.note and facts["result"] is None:
        return "launch_unknown", w.note
    if w.status in (WorkerStatus.FAILED, WorkerStatus.BLOCKED):
        if last == "timeout":
            return "timeout", "the worker reached its maximum run time and was stopped"
        if last.startswith(("launch_error", "policy_install")):
            return "launch_error", last
    if re.search(r"(?<!\d)429(?!\d)|rate.?limit", text, re.I):
        return "rate_limited", "HTTP 429 from the provider route"
    if re.search(r"prompt is too long|context (window|length|limit)|maximum context", text, re.I):
        return "context_exhausted", "the session ran out of context"
    if re.search(r"(?<!\d)503(?!\d)|service unavailable|overloaded", text, re.I):
        return "unavailable", "HTTP 503 from the provider route"
    # Only an error in the form the API client reports it, at the start of the worker's error text: a tool of the worker that
    # could not connect somewhere, or a sentence about an API error, is not the provider's failure. Neither is a refused request (4xx).
    api = re.search(r'(?:^|"result": ")\s*(API (?:Error|returned)\b[^\n]{0,400})', text, re.I | re.M)
    api = None if api and re.match(r"API Error:? *\(?4\d\d(?!\d)", api.group(1), re.I) else api
    if api and re.search(r"API Error:? *\(?5\d\d(?!\d)|unable to connect|connection (?:error|refused|reset|closed)|ECONN\w+|ENOTFOUND|EAI_AGAIN|fetch failed"
                         r"|timed? ?out|ETIMEDOUT", api.group(1), re.I):
        return "unavailable", "the provider route could not be reached or did not answer in time"
    if api and re.search(r"(?:empty|malformed|invalid|unparsable|unexpected end of|not valid) [^\n]{0,40}(?:response|JSON|body|stream)", api.group(1), re.I):
        return "invalid_answer", "the provider route sent an answer that cannot be used"
    if w.exit_code in (130, 0xC000013A, 0xC000013A - (1 << 32), -2) or "error_during_execution" in text:
        return "interrupted", f"the session was interrupted (exit code {w.exit_code})"
    if w.status == WorkerStatus.EXITED:
        return "interrupted", "the worker exited 0 without a final success result"
    if w.status == WorkerStatus.STOPPED:
        return "interrupted", w.note or "the worker was stopped"
    if w.status == WorkerStatus.LOST or facts["result"] is None:
        return "dead_process", w.note or f"the process ended without a result ({last or 'no exit code'})"
    return "worker_error", f"the worker reported an error ({last})"


def _changed_path(line: str) -> str:
    """The path in one ``git status --porcelain=v2`` entry."""
    return line.split(" ", {"1": 8, "2": 9, "u": 10}.get(line[:1], 1))[-1].split("\t")[0]


# ------------------------------------------------------------------ ports

@dataclass
class Ports:
    """What differs between production and a test. Every callable may raise: the driver records it and retries, bounded.

    ``registry(task_id, status)`` -> (is it so now, reason if not)
    ``publish(worker, entry)`` -> {"ok", "ref", "detail"}
    ``review(worker, entry)`` -> {"verdict": APPROVE | CHANGES_REQUESTED | PENDING, "reviewer", "diff", "findings"}
    ``merge(entry)`` -> {"outcome": MERGED | REFUSED | WAIT, "detail"}
    ``scanner(store, registry_view, root)`` -> an object with the ``scan()`` of ``worker_tests.WorkerTestScanner``"""
    registry: Callable[[str, str], Tuple[bool, str]]
    publish: Callable[[Worker, Dict[str, Any]], Dict[str, Any]]
    review: Callable[[Worker, Dict[str, Any]], Dict[str, Any]]
    merge: Callable[[Dict[str, Any]], Dict[str, Any]]
    scanner: Callable[..., Any] = worker_tests.WorkerTestScanner
    mode: str = SIMULATED                  # only live_ports() says "live"


def _reviews(w: Worker) -> bool:
    return w.role in ("review", "reviewer") or w.allocation.get("role") == "review"


class _ToTest:
    """The worker registry as the test scanner sees it: of the driven tasks only the current worker of the one that
    entered stage TEST first. One runner works at a time anyway, and a waiting task is not evaluated on every pass.

    The scanner looks only at workers that ended recently. Here the driver asks for the test, for a head that may be new
    although the worker ended days ago (a slow review, a base that moved), so its end is given as now, in a copy."""

    def __init__(self, orch: "Orchestrator") -> None:
        self._o = orch

    @property
    def workers(self) -> Dict[str, Worker]:
        tasks = self._o.doc["tasks"]
        first = min((e["updated"], t) for t, e in tasks.items() if e["stage"] == "TEST")[1] if any(
            e["stage"] == "TEST" for e in tasks.values()) else None
        wanted = {t: e.get("worker_id") if t == first else None for t, e in tasks.items()}
        now = utc_iso(self._o.clock())
        return {k: replace(w, role="worker", ended_at=now) if w.task_id == first else w
                for k, w in self._o.registry.workers.items() if wanted.get(w.task_id, k) == k}


# ------------------------------------------------------------------ the driver

class Orchestrator:
    def __init__(self, root: Any, sup: Optional[Supervisor], ports: Optional[Ports], *, store: Optional[StateStore] = None,
                 limits: Tuple[int, int] = (2, 2), base: str = "main", base_env: Optional[Mapping[str, str]] = None,
                 free_memory: Callable[[], Optional[int]] = memory_guard.free_memory_mb,
                 clock: Optional[Callable[[], float]] = None) -> None:
        self.root, self.sup, self.ports = Path(root), sup, ports
        self.store = store or sup.store
        self.registry = sup.registry if sup is not None else WorkerRegistry(self.store)
        self.limits, self.base, self.origin = limits, base, f"origin/{base}"
        self.base_env, self.free_memory = base_env, free_memory
        self.clock = clock or (sup.clock if sup is not None else time.time)
        self.git = integrate.real_git_runner(self.root)
        self.doc = self._load()
        self._scanner: Any = None
        self._selected = float("-inf")
        self._fetched = False

    # ------------------------------------------------------------ state

    def _load(self) -> Dict[str, Any]:
        doc = self.store.read(DOC, default=None)
        if doc is None:
            doc = {"schema": SCHEMA, "tasks": {}, "queue": [], "recoveries": [], "reviews": [], "last_success": None}
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("tasks"), dict):
            raise RuntimeError("the orchestrate state document has an unknown format: refusing to guess")
        return doc

    def _save(self) -> None:
        self.doc.update(updated=utc_iso(self.clock()), mode=self.ports.mode if self.ports else self.doc.get("mode"),
                        limits={"workers": self.limits[0], "per_route": self.limits[1]})
        self.store.write(DOC, self.doc)

    def _event(self, kind: str, e: Mapping[str, Any], **data: Any) -> None:
        self.store.append_event("cycle_" + kind, task_id=e["task_id"], stage=e["stage"], worker_id=e.get("worker_id"), **data)

    def _go(self, e: Dict[str, Any], stage: str, detail: str = "", **fields: Any) -> str:
        """Record a stage change; the caller returns this text as what it did."""
        e.update(fields, stage=stage, waiting="", updated=utc_iso(self.clock()))
        self._save()
        self._event("stage", e, detail=detail[:300])
        return f"{e['task_id']}: {stage}" + (f" ({detail[:300]})" if detail else "")

    @staticmethod
    def _wait(e: Dict[str, Any], why: str) -> str:
        e["waiting"] = str(scrub(why))[:400]
        return ""

    def _record(self, e: Dict[str, Any], kind: str, action: str, detail: str, **more: Any) -> None:
        rec = {"at": utc_iso(self.clock()), "task_id": e["task_id"], "worker_id": e.get("worker_id"), "kind": kind,
               "action": action, "detail": detail[:300], **more}
        self.doc["recoveries"] = (self.doc["recoveries"] + [scrub(rec)])[-KEEP:]
        self._event("recovery", e, kind_of_failure=kind, action=action, detail=detail[:300], **more)

    # ------------------------------------------------------------ git facts

    def _wt(self, e: Mapping[str, Any]) -> Callable[[Sequence[str]], Tuple[int, bytes]]:
        return integrate.real_git_runner(Path(e["worktree"]))

    @staticmethod
    def _txt(out: Tuple[int, bytes]) -> str:
        if out[0] != 0:
            raise RuntimeError("a git command failed")
        return out[1].decode("utf-8", "replace").strip()

    def _tasks(self) -> Dict[str, Dict[str, Any]]:
        doc = json.loads(self._txt(self.git(["show", f"{self.origin}:ACTIVE_TASKS.json"])))
        return {t["id"]: t for t in doc["tasks"]}

    def _fetch(self, again: bool = False) -> None:
        """Bring origin up to date, once per pass unless ``again``."""
        if again or not self._fetched:
            self._txt(self.git(["fetch", "--quiet", "origin"]))
            self._fetched = True

    def _tip(self, e: Mapping[str, Any]) -> str:
        rc, out = self.git(["rev-parse", "--verify", "--quiet", "refs/heads/" + e["branch"]])
        return out.decode("utf-8", "replace").strip() if rc == 0 else ""

    def _found_merged(self, e: Dict[str, Any]) -> str:
        """Main may already contain the task's work: merged by a person, or by this driver right before it died. Asked before
        every stage that would otherwise start a worker, publish, review or merge; "" when it is not merged."""
        self._fetch()
        head = self._tip(e) or e.get("head")
        if not head or self.git(["merge-base", "--is-ancestor", head, self.origin])[0] != 0:
            return ""
        if head != e.get("head"):                                       # CHECK has not seen this head: is there any work in it?
            if head in self._txt(self.git(["rev-list", "--first-parent", self.origin])).split():
                return ""                                               # main's own line: no commit of the branch
            if not e.get("start"):                                      # an entry of an older driver
                e["start"] = head
                return self._block(e, f"{self.origin} contains the branch, but the state does not say where the task started on it: "
                                      "check whether the task's work is merged; --unblock works on the task again")
            if int(self._txt(self.git(["rev-list", "--count", "--first-parent", "--no-merges", f"{e['start']}..{head}"]))) < 1:
                return ""                                               # only an earlier pull request of this branch is merged
        self._kept(e)
        return self._closing(e, head, f"found merged in {self.origin}")

    def _closing(self, e: Dict[str, Any], head: str, detail: str) -> str:
        merges = self._txt(self.git(["rev-list", "--merges", "--ancestry-path", f"{head}..{self.origin}"])).split()
        return self._go(e, "CLOSING", detail, head=head, merge_commit=merges[-1] if merges else head)

    def _kept(self, e: Dict[str, Any]) -> None:
        """Record where unfinished work is. Nothing is stashed, reset or removed."""
        if not os.path.isdir(e["worktree"]):
            return
        st = testreq._status(self._wt(e))
        if st is not None and st[1]:
            e["kept_work"] = {"worktree": e["worktree"], "head": st[0], "at": utc_iso(self.clock()),
                              "uncommitted": [_changed_path(line) for line in st[1].splitlines()][:20]}

    # ------------------------------------------------------------ failure handling

    def _again(self, e: Dict[str, Any], kind: str, detail: str, *, new_worker: bool, findings: str = "",
               retry_after: Optional[int] = None) -> str:
        """One failure of ``kind``: retry after a wait, change the route, or block. The only place that decides this."""
        self._kept(e)
        n = e["attempts"][kind] = e["attempts"].get(kind, 0) + 1
        w = self.registry.workers.get(e.get("worker_id") or "")
        limit = RETRIES.get(kind, 0)
        stopped = w is not None and w.status == WorkerStatus.BLOCKED and not new_worker     # the lifecycle's own restart budget
        if n > limit or stopped:
            why = f"{kind}: {detail}; " + ("the worker's restart budget is used up" if stopped else f"{limit} retries used")
            other = self._fallback(e) if kind in ROUTE_FAILURES else None
            if other is None:
                return self._block(e, why + (", and no other verified route of at least the same capability"
                                             if kind in ROUTE_FAILURES else ""))
            old = e["route"]
            change = {"from": f"{old['provider']}/{old['model']}", "to": f"{other['provider']}/{other['model']}"}
            e["tried_routes"].append([old["provider"], old["model"]])
            self._retire(w, f"replaced: {kind}")
            e["attempts"][kind] = 0
            self._record(e, kind, "fallback", detail, **change)
            return self._go(e, "LAUNCH", f"{kind}: fallback from {change['from']} to {change['to']}", route=other,
                            new_worker=True, not_before=None)
        wait = min(WAIT_S.get(kind, DEFAULT_WAIT_S) * 2 ** (n - 1), MAX_WAIT_S)
        wait = max(wait, float(retry_after or 0))                       # a stated retry-after is never shortened
        until = utc_iso(self.clock() + wait + 1)                        # + 1: the stored time has whole seconds
        self._record(e, kind, "retry", detail, attempt=n, of=limit, not_before=until, retry_after=retry_after)
        return self._go(e, "LAUNCH", f"{kind}, retry {n} of {limit}: {detail}", not_before=until, new_worker=new_worker,
                        findings=str(scrub(findings or detail))[:6000])

    def _fallback(self, e: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Another verified route for the same role with at least the capability of the present one, or None."""
        tried = {tuple(r) for r in e["tried_routes"]} | {(e["route"]["provider"], e["route"]["model"])}
        try:
            routes = worker_spawner.load_verified_routes(dispatch_routing.registry_path(self.store.directory))
            return model_allocation.allocate("implementation", [
                r for r in routes if r.capability >= e["route"]["capability"] and (r.provider, r.model) not in tried]).to_dict()
        except (worker_spawner.SpawnRefused, model_allocation.AllocationRefused):
            return None

    def _retire(self, w: Optional[Worker], reason: str) -> None:
        """A LOST worker holds a slot until it is retired; one whose pid may still be alive keeps holding it."""
        if w is not None and w.status == WorkerStatus.LOST and not self.sup.pid_probe(w.pid):
            self.sup.retire(w.worker_id, reason)

    def _block(self, e: Dict[str, Any], reason: str, *, hold_slot: bool = False) -> str:
        self._kept(e)
        if not hold_slot:
            self._retire(self.registry.workers.get(e.get("worker_id") or ""), "task blocked: " + reason[:100])
        self._record(e, "blocked", "blocked", reason)
        return self._go(e, "BLOCKED", reason, blocked_reason=str(scrub(reason))[:500], blocked_at_stage=e["stage"])

    def unblock(self, task_id: str, reason: str) -> str:
        """A person's decision: try a BLOCKED task again with fresh budgets, in the worktree it already has."""
        e = self.doc["tasks"].get(task_id)
        if e is None or e["stage"] != "BLOCKED" or not reason.strip():
            raise RuntimeError("only a BLOCKED task can be unblocked, with a reason")
        self._retire(self.registry.workers.get(e.get("worker_id") or ""), "unblocked: " + reason.strip()[:100])
        self._record(e, "blocked", "unblocked", reason.strip())
        back = e.get("blocked_at_stage")
        stage = back if back in ("CHECK", "TEST", "PUBLISH", "REVIEW", "MERGE", "CLOSING", "ACTIVATING") else "LAUNCH"
        return self._go(e, "CHECK" if stage in ("TEST", "PUBLISH", "REVIEW", "MERGE") else stage, "unblocked: " + reason.strip(),
                        attempts={}, tried_routes=[], blocked_reason="", new_worker=True, not_before=None)

    # ------------------------------------------------------------ one pass

    def step(self) -> List[str]:
        """One pass. Returns what changed, for display only: the state document and git are the record."""
        if self._scanner is None:                                       # first pass of this process
            if not self.ports or self.sup is None:
                raise RuntimeError("a read-only driver cannot act")
            self.sup.recover()                                          # marks vanished workers LOST; starts nothing
            self._scanner = self.ports.scanner(self.store, _ToTest(self), self.root)
            self._scanner.scan()                                        # the scanner only tests workers that end after its first scan
        self._fetched = False
        self.sup.monitor()
        if worker_tests.enabled() and any(e["stage"] == "TEST" for e in self.doc["tasks"].values()):
            self._scanner.scan()
        done: List[str] = []
        for e in list(self.doc["tasks"].values()):
            if e["stage"] in FINISHED:
                continue
            try:
                done.append(getattr(self, "_do_" + e["stage"].lower())(e))
                e["attempts"].pop("driver_error", None)                 # only errors in a row count
            except Exception as exc:                                    # noqa: BLE001 - recorded, bounded, never raised
                done.append(self._error(e, exc))
        if any(done) or self.clock() - self._selected >= SELECT_EVERY_S:   # nothing moved a moment ago: the queue is the same
            done += self._select()
            self._selected = self.clock()
        self._save()
        return [str(scrub(d)) for d in done if d]

    def _error(self, e: Dict[str, Any], exc: Exception) -> str:
        """An operation of the driver itself failed: the same stage is tried again, a few times."""
        n = e["attempts"]["driver_error"] = e["attempts"].get("driver_error", 0) + 1
        what = f"{type(exc).__name__}: {str(exc)[:200]}"
        if n > RETRIES["driver_error"]:
            return self._block(e, f"stage {e['stage']} failed {n} times: {what}")
        self._record(e, "driver_error", "retry", what, attempt=n, of=RETRIES["driver_error"])
        return self._wait(e, f"stage {e['stage']} failed, tried again: {what}")

    # ------------------------------------------------------------ select

    def queue(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """(tasks to start now, waiting tasks with their reasons), highest priority first. Reads only."""
        rec = task_select.select(self.root, self.store, self.store.directory, free_memory=self.free_memory)
        reg = json.loads((self.root / "ACTIVE_TASKS.json").read_text(encoding="utf-8"))
        tasks = {t["id"]: t for t in reg["tasks"]}
        prio = lambda t: t.get("priority") if isinstance(t.get("priority"), int) else 0      # noqa: E731
        needs = lambda t: tasks.get(t, {}).get("exclusive_resources") or []                   # noqa: E731
        held = [t for t, e in self.doc["tasks"].items() if e["stage"] != "DONE"]       # a BLOCKED task keeps its unmerged work
        used = sum(1 for e in self.doc["tasks"].values() if e["stage"] in WORKER_STAGES or (
            e["stage"] == "BLOCKED" and getattr(self.registry.workers.get(e["worker_id"] or ""), "status", "")
            in WorkerStatus.ACTIVE + (WorkerStatus.LOST,)))              # its process may still run
        owner = {r: t for t in [i for i, t in tasks.items() if t.get("status") in gov_tasks.ACTIVE_STATUSES] + held for r in needs(t)}
        start, waiting = [], []
        for v in sorted(rec["verdicts"], key=lambda v: -prio(tasks[v["task_id"]])):     # stable: registry order within a priority
            tid = v["task_id"]
            if tid in self.doc["tasks"]:
                continue
            reasons = list(v["reasons"])
            conflict = dispatch_routing.path_conflict(tid, held, {**reg, "tasks": reg["tasks"] + [
                {"id": t, "owned_paths": self.doc["tasks"][t]["owned_paths"]} for t in held if t in self.doc["tasks"]]})
            if conflict:
                reasons.append(conflict.replace("which has a worker", "which is not merged yet"))
            reasons += [f"exclusive resource {r} is held by {owner[r]}" for r in needs(tid) if r in owner]
            if not reasons and used >= self.limits[0]:
                reasons.append(f"waiting for a worker slot ({used} of {self.limits[0]} in use)")
            if reasons:
                waiting.append({"task_id": tid, "priority": prio(tasks[tid]), "reasons": reasons})
            else:
                start.append(tasks[tid])
                held.append(tid)
                owner.update({r: tid for r in needs(tid)})
                used += 1
        return start, waiting

    def _select(self) -> List[str]:
        try:
            start, self.doc["queue"] = self.queue()
            self.doc["queue_error"] = ""
        except Exception as exc:                                        # noqa: BLE001 - work in progress goes on; nothing new starts
            self.doc["queue_error"] = f"no task can be selected: {type(exc).__name__}: {str(exc)[:200]}"
            return []
        out = []
        for t in start:
            e = self.doc["tasks"][t["id"]] = {
                "task_id": t["id"], "stage": "ACTIVATING", "branch": t["branch"], "owned_paths": list(t["owned_paths"]),
                "worktree": os.path.abspath(os.path.join(str(self.root), t["worktree"])), "worker_id": None, "route": None,
                "tried_routes": [], "attempts": {}, "new_worker": True, "not_before": None, "findings": "", "waiting": "",
                "start": "", "selected_at": utc_iso(self.clock())}
            out.append(self._go(e, "ACTIVATING", "selected: eligible, no path conflict, a worker slot is free"))
        return out

    # ------------------------------------------------------------ stages

    def _do_activating(self, e: Dict[str, Any]) -> str:
        ok, why = self.ports.registry(e["task_id"], "ACTIVE")
        return self._go(e, "LAUNCH") if ok else self._wait(e, why)

    def _choose_route(self, e: Dict[str, Any], busy: List[Worker]) -> Dict[str, Any]:
        routes = worker_spawner.load_verified_routes(dispatch_routing.registry_path(self.store.directory))
        free = [r for r in routes if sum(1 for w in busy if (w.provider, w.model) == (r.provider, r.model)) < self.limits[1]]
        return model_allocation.allocate("implementation", free or routes).to_dict()

    def _unjudged(self, e: Dict[str, Any]) -> Optional[Worker]:
        """The newest worker of this task whose latest run the driver has not judged yet: it died after it started (or
        assigned) the worker and before it could write that down, or someone assigned the worker by hand. Every launch has its
        own session id, written to the registry before the process starts, so a run is never taken for an earlier one."""
        mine = [w for w in self.registry.for_task(e["task_id"]) if not _reviews(w) and (
            w.active or w.status == WorkerStatus.LOST or w.owner_stream == "cycle" or w.worker_id == e.get("worker_id"))]
        w = max(mine, key=lambda x: (x.active, x.assigned_at or ""), default=None)
        return w if w is not None and (w.status == WorkerStatus.ASSIGNED or w.session_id not in (None, *e.get("judged", []))) else None

    def _do_launch(self, e: Dict[str, Any]) -> str:
        tid = e["task_id"]
        mine = self._unjudged(e)
        if mine is not None and mine.branch != e["branch"]:
            return self._block(e, f"duplicate assignment: {mine.worker_id} works for this task on {mine.branch}")
        if e.get("start") == "" or (mine is None and not e["worker_id"]):
            # What main already has of the branch before a worker of this task starts: saved first, it is never the task's work.
            self._fetch()
            e["start"] = self._txt(self.git(["merge-base", self.origin, self._tip(e) or self.origin]))
            self._save()
        if mine is not None:
            e["route"] = e["route"] or dict(mine.allocation) or {"provider": mine.provider, "model": mine.model, "capability": 5}
            if mine.status != WorkerStatus.ASSIGNED:                     # it was started: RUNNING watches it or judges how it ended
                self._record(e, "duplicate_assignment", "adopted", f"{mine.worker_id} was already started for this task")
                return self._go(e, "RUNNING", f"adopted {mine.worker_id}", worker_id=mine.worker_id)
        until = parse_iso(e.get("not_before"))
        if until is not None and self.clock() < until:
            return self._wait(e, f"retry not before {e['not_before']}")
        merged = self._found_merged(e)
        if merged:
            return merged
        known_tasks = self._tasks()
        task = known_tasks[tid]
        if task.get("status") in cycle.DONE_STATUSES:
            return self._block(e, f"the registry says {task['status']}, but {self.origin} does not contain the task's branch")
        if not os.path.isdir(e["worktree"]):
            self._txt(self.git(["worktree", "add", e["worktree"], e["branch"]] if self._tip(e) else
                               ["worktree", "add", "-b", e["branch"], e["worktree"], self.origin]))
        old = self.registry.workers.get(e.get("worker_id") or "")
        restart = old is not None and not e["new_worker"] and mine is None
        if not restart:
            self._retire(old, "replaced by a new worker")
        busy = [w for w in self.registry.list(WorkerStatus.ACTIVE + (WorkerStatus.LOST,)) if w is not mine and not (restart and w is old)]
        try:
            route = e["route"] or self._choose_route(e, busy)
        except (worker_spawner.SpawnRefused, model_allocation.AllocationRefused) as exc:
            return self._wait(e, f"no route: {exc}")
        registry = {"tasks": [{"id": t, "owned_paths": x["owned_paths"]} for t, x in self.doc["tasks"].items()]
                    + [t for i, t in known_tasks.items() if i not in self.doc["tasks"]]}
        gate = dispatch_routing.decide_worker_dispatch(
            provider=route["provider"], model=route["model"], state_dir=self.store.directory, base_env=self.base_env,
            free_memory_mb=self.free_memory(),
            **dispatch_routing.occupancy(busy, tid, route["provider"], route["model"], registry, self.limits))
        if not gate.allowed:
            return self._wait(e, "dispatch refused: " + gate.reason)
        prompt = self.store.directory / "prompts" / f"cycle-{tid}.md"
        os.makedirs(str(prompt.parent), exist_ok=True)
        self.store.atomic_write_bytes(prompt, build_prompt(task, e).encode("utf-8"))
        try:
            if mine is not None:                                         # assigned, never launched
                self._record(e, "duplicate_assignment", "adopted", f"{mine.worker_id} was already assigned to this task")
                w = self.sup.spawn(mine.worker_id)
            elif restart:
                w = self.sup.restart(old.worker_id)
            else:
                w = self.sup.assign(task_id=tid, role="worker", branch=e["branch"], worktree=e["worktree"], owner_stream="cycle",
                                    model=gate.model, provider=gate.provider, prompt_file=str(prompt), allocation=route)
                w = self.sup.spawn(w.worker_id)
        except BackoffActive as exc:
            return self._wait(e, str(exc))
        except WorkerBlocked as exc:
            return self._block(e, str(exc))
        except DuplicateWorkerError as exc:                              # another task holds this worktree
            return self._block(e, f"duplicate assignment: {exc}")
        return self._go(e, "RUNNING", f"worker {w.worker_id} {w.status} on {route['provider']}/{route['model']}",
                        worker_id=w.worker_id, route=route)

    def _do_running(self, e: Dict[str, Any]) -> str:
        w = self.registry.workers.get(e["worker_id"])
        if w is None:
            return self._again(e, "stale_record", f"the worker registry has no record of {e['worker_id']}", new_worker=True)
        if w.status in WorkerStatus.ACTIVE:
            owned = w.pid is not None and self.sup.launcher.owns(w.pid)
            if w.status == WorkerStatus.STALE and owned:
                e["stopped_for"] = "stale"
                self.sup.stop(w.worker_id)                               # its files stay in the worktree
                return self._wait(e, "no sign of life from the worker: it is being stopped")
            started = parse_iso(w.started_at)
            if not owned and started is not None and self.clock() - started > self.sup.policy.max_runtime_s:
                return self._block(e, f"worker {w.worker_id} (pid {w.pid}) is over its run time and was started by an earlier "
                                      "process: it is never signalled from here; stop it by hand")
            return self._wait(e, f"worker {w.worker_id} is {w.status}" + ("" if owned else ", started by an earlier driver process"))
        facts = self._log(w)
        e["judged"] = (e.get("judged", []) + [w.session_id])[-20:]       # written together with the stage that follows from it
        if facts["result"] == "success" and w.status == WorkerStatus.LOST:
            # It ended while no driver watched. The exit code was not seen; the log says how it ended and CHECK reads git.
            w.status, w.exit_code, w.note = WorkerStatus.EXITED, 0, "ended unobserved; the log ends with a success result"
            self.registry.update(w)
            self._record(e, "dead_process", "result_adopted", w.note)
        if w.status == WorkerStatus.EXITED and facts["result"] == "success":
            return self._go(e, "CHECK", f"worker {w.worker_id} finished")
        kind, detail = classify_failure(w, facts)
        stopped_for = e.pop("stopped_for", None)
        if w.status == WorkerStatus.STOPPED and stopped_for:
            kind, detail = stopped_for, "no sign of life within the stale window; the worker was stopped"
        if kind == "launch_unknown":
            return self._block(e, "the driver stopped during a launch: check for a running worker session before unblocking",
                               hold_slot=True)
        # EXITED cannot be restarted by the lifecycle: it gets a new worker record in the same worktree.
        return self._again(e, kind, detail, new_worker=w.status == WorkerStatus.EXITED, retry_after=facts["retry_after"])

    def _log(self, w: Worker) -> Dict[str, Any]:
        def tail(p: Path) -> str:
            try:
                with open(str(p), "rb") as fh:
                    fh.seek(max(0, os.path.getsize(str(p)) - 262144))
                    return fh.read().decode("utf-8", "replace")
            except OSError:
                return ""
        out = self.sup.stdout_path(w)
        return log_facts(tail(out), tail(out.with_name(f"run-{w.restart_count}.stderr.log")))

    def _ahead(self, e: Dict[str, Any]) -> str:
        """Approved tasks go to main one after another: each merge moves the base, so tests run side by side would be lost."""
        lane = sorted((x["review"]["at"], t) for t, x in self.doc["tasks"].items()
                      if x["stage"] in ("CHECK", "TEST", "PUBLISH", "REVIEW", "MERGE", "CLOSING")
                      and (x.get("review") or {}).get("verdict") == "APPROVE" and x["review"]["diff"] == x["diff"])
        return lane[0][1] if lane and e["task_id"] in [t for _, t in lane[1:]] else ""

    def _do_check(self, e: Dict[str, Any]) -> str:
        """Commit complete, changed files inside the owned paths, base contained. Then the head is fixed for the tests."""
        if self._ahead(e):
            return self._wait(e, f"merge queue: {self._ahead(e)} is integrated first")
        merged = self._found_merged(e)
        if merged:
            return merged
        ok, why = self.sup.check_worktree(e["worktree"], e["branch"])
        if not ok:
            return self._block(e, f"worktree check: {why}")
        git = self._wt(e)
        st = testreq._status(git)
        if st is None:
            raise RuntimeError("the worktree status cannot be read")
        if st[1]:
            self._kept(e)
            return self._again(e, "incomplete_commit", "uncommitted files: " + ", ".join(e["kept_work"]["uncommitted"]), new_worker=True,
                               findings="The worktree holds uncommitted work of an earlier attempt. Finish it and commit it:\n" + st[1][:2000])
        if int(self._txt(git(["rev-list", "--count", "--no-merges", f"{self.origin}..HEAD"]))) < 1:
            return self._again(e, "incomplete_commit", "the branch has no commit of its own", new_worker=True)
        merge_base = self._txt(git(["merge-base", self.origin, "HEAD"]))
        files = self._txt(git(["-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", merge_base, "HEAD"])).splitlines()
        outside = [f for f in files if not any(gov_tasks.covers(p, f) for p in e["owned_paths"])]
        if outside:
            return self._again(e, "scope", "files outside the owned paths: " + ", ".join(outside[:10]), new_worker=True)
        if git(["merge-base", "--is-ancestor", self.origin, "HEAD"])[0] != 0:
            if git(["merge", "--no-edit", self.origin])[0] != 0:
                git(["merge", "--abort"])
                return self._again(e, "merge_conflict", f"{self.origin} does not merge cleanly into the branch", new_worker=True,
                                   findings=f"Run: git merge {self.origin}. Resolve the conflicts inside your owned paths and commit.")
        head, diff = self._txt(git(["rev-parse", "HEAD"])), integrate.diff_hash(git, self.origin, "HEAD")
        if not diff:
            raise RuntimeError("the diff hash cannot be computed")
        return self._go(e, "TEST", f"head {head[:12]} diff {diff}, {len(files)} file(s) in scope", head=head, diff=diff, kept_work=None)

    def _do_test(self, e: Dict[str, Any]) -> str:
        if not worker_tests.enabled():
            return self._wait(e, f"task tests are switched off ({worker_tests.ENV_SWITCH})")
        t = ((self.store.read(worker_tests.DOC, default=None) or {}).get("entries") or {}).get(e["worker_id"]) or {}
        if t.get("state") == "BLOCKED":
            return self._block(e, "task tests: " + str(t.get("detail")))
        if t.get("head") != e["head"] or t.get("diff_sha256") != e["diff"]:
            status = self._tasks()[e["task_id"]].get("status")
            if status in cycle.DONE_STATUSES + ("BLOCKED",):             # the scanner does not test such a task
                return self._found_merged(e) or self._block(e, f"the registry says {status}: its tests are not run")
            return self._wait(e, f"task tests: not started yet for head {e['head'][:12]}")
        if t.get("state") not in ("PASSED", "FAILED"):
            return self._wait(e, "task tests: " + str(t.get("detail")))
        if t["state"] == "PASSED":
            return self._go(e, "PUBLISH", t["detail"], tested_head=e["head"])
        rec, _ = testreq.EvidenceStore(self.store.directory).load(e["task_id"], e["head"])
        tails = [str(r.get("output_tail") or "")[-2500:] for r in (rec or {}).get("results", []) if r.get("status") == "failed"]
        return self._again(e, "tests_failed", t["detail"], new_worker=True, findings=t["detail"] + "\n" + "\n".join(tails))

    def _do_publish(self, e: Dict[str, Any]) -> str:
        merged = self._found_merged(e)
        if merged:
            return merged
        r = self.ports.publish(self.registry.get(e["worker_id"]), e)
        if not r.get("ok"):
            n = e["attempts"]["publish_failed"] = e["attempts"].get("publish_failed", 0) + 1
            if n > RETRIES["publish_failed"]:
                return self._block(e, f"publishing failed {n} times: {r.get('detail')}")
            self._record(e, "publish_failed", "retry", str(r.get("detail")), attempt=n, of=RETRIES["publish_failed"])
            return self._wait(e, f"publishing failed: {r.get('detail')}")
        e["ref"] = r.get("ref")
        return self._go(e, "REVIEW" if self._same(e) else "CHECK", f"published {r.get('ref')}")

    def _same(self, e: Dict[str, Any]) -> bool:
        """Are head and diff still the ones that were tested?"""
        git = self._wt(e)
        return (self._txt(git(["rev-parse", "HEAD"])) == e["head"] == e.get("tested_head")
                and integrate.diff_hash(git, self.origin, "HEAD") == e["diff"])

    def _do_review(self, e: Dict[str, Any]) -> str:
        merged = self._found_merged(e)
        if merged:
            return merged
        done = e.get("review") or {}
        if done.get("verdict") == "APPROVE" and done.get("diff") == e["diff"]:
            return self._go(e, "MERGE", f"diff {e['diff']} was already approved by {done['reviewer']}")
        w = self.registry.get(e["worker_id"])
        r = self.ports.review(w, e)
        verdict, reviewer, diff = r.get("verdict"), str(r.get("reviewer") or "").strip(), r.get("diff")
        if verdict == "PENDING":
            return self._wait(e, "review: " + str(r.get("findings") or "requested"))
        authors = {x.casefold() for o in self.registry.for_task(e["task_id"]) if not _reviews(o) for x in (o.worker_id, o.model, f"{o.provider}/{o.model}")}
        bad = ("no reviewer id" if not reviewer else "the reviewer is the author" if reviewer.casefold() in authors else
               f"the review is for diff {diff}, not {e['diff']}" if diff != e["diff"] else
               f"unknown verdict {verdict!r}" if verdict not in ("APPROVE", "CHANGES_REQUESTED") else "")
        if bad:
            n = e["attempts"]["review_invalid"] = e["attempts"].get("review_invalid", 0) + 1
            if n > RETRIES["review_invalid"]:
                return self._block(e, "no valid independent review: " + bad)
            self._record(e, "review_invalid", "retry", bad, attempt=n, of=RETRIES["review_invalid"])
            return self._wait(e, "review not accepted: " + bad)
        rec = {"at": utc_iso(self.clock()), "task_id": e["task_id"], "head": e["head"], "diff": diff, "verdict": verdict,
               "reviewer": reviewer, "author": w.worker_id, "findings": str(scrub(r.get("findings") or ""))[:4000]}
        e["review"] = rec
        self.doc["reviews"] = (self.doc["reviews"] + [rec])[-KEEP:]
        self._event("review", e, verdict=verdict, reviewer=reviewer, diff=diff)
        if verdict == "APPROVE":
            return self._go(e, "MERGE", f"diff {diff} approved by {reviewer}")
        return self._again(e, "review_rejected", f"{reviewer} requested changes for diff {diff}", new_worker=True, findings=rec["findings"])

    def _do_merge(self, e: Dict[str, Any]) -> str:
        merged = self._found_merged(e)                                   # also after a crash between the merge and its record
        if merged:
            return merged
        if self._ahead(e):
            return self._wait(e, f"merge queue: {self._ahead(e)} is integrated first")
        if not self._same(e) or e["review"]["diff"] != e["diff"]:
            return self._go(e, "CHECK", "the branch or the base changed after the tests or the review")
        r = self.ports.merge(e)
        detail = str(r.get("detail") or "")
        if r.get("outcome") == "WAIT":
            return self._wait(e, "merge gate: " + detail)
        self._fetch(again=True)
        if self.git(["merge-base", "--is-ancestor", e["head"], self.origin])[0] == 0:       # git decides, not the gate's answer
            return self._closing(e, e["head"], "merged")
        if r.get("outcome") == "MERGED":
            detail = f"the gate reported a merge, but {self.origin} does not contain it"
        # A base that moved is not the task's fault (another task merged): CHECK merges it in and the tests run again.
        behind = self._wt(e)(["merge-base", "--is-ancestor", self.origin, "HEAD"])[0] != 0
        kind = "base_moved" if behind else "merge_refused"
        n = e["attempts"][kind] = e["attempts"].get(kind, 0) + 1
        if n > RETRIES[kind]:
            return self._block(e, f"the merge gate refused {n} times: {detail}")
        self._record(e, kind, "retry", "the merge gate refused: " + detail, attempt=n, of=RETRIES[kind])
        return self._go(e, "CHECK", "merge refused, checked again: " + detail)

    def _do_closing(self, e: Dict[str, Any]) -> str:
        ok, why = self.ports.registry(e["task_id"], "COMPLETED")
        if not ok:
            return self._wait(e, why)
        self.doc["last_success"] = {"task_id": e["task_id"], "at": utc_iso(self.clock()), "merge_commit": e["merge_commit"]}
        return self._go(e, "DONE", f"merge commit {e['merge_commit'][:12]}")

    # ------------------------------------------------------------ read-only view

    def plan(self) -> Dict[str, Any]:
        """What the next step would do and why. Writes nothing, starts nothing, fetches nothing."""
        start, waiting = self.queue()
        going = [{"task_id": t, "stage": e["stage"], "next": NEXT[e["stage"]],
                  "why": e.get("blocked_reason") if e["stage"] == "BLOCKED" else e.get("waiting") or ""}
                 for t, e in self.doc["tasks"].items() if e["stage"] != "DONE"]
        return {"limits": {"workers": self.limits[0], "per_route": self.limits[1]}, "in_progress": going,
                "would_select": [t["id"] for t in start], "queue": waiting, "last_success": self.doc.get("last_success"),
                "mode": self.doc.get("mode")}


def build_prompt(task: Mapping[str, Any], e: Mapping[str, Any]) -> str:
    """The worker's prompt: recorded facts of the task plus what the last attempt left open."""
    lines = lambda key: "\n".join(f"- {x}" for x in task.get(key) or [])                 # noqa: E731
    text = (f"# {task['id']}: {task.get('title')}\n\n{task.get('description')}\n\nOwned paths (change nothing else):\n{lines('owned_paths')}\n\n"
            f"Acceptance criteria:\n{lines('acceptance_criteria')}\n\nTest requirements (run by the Supervisor on your commit):\n"
            f"{lines('test_requirements')}\n\nWork only in this worktree, on branch {e['branch']}. Commit your work with explicit paths. "
            "Do not push, merge or open a pull request.\n")
    if e.get("findings"):
        text += ("\n## Open from the previous attempt\nThe worktree may hold unfinished work of that attempt: keep it and continue. "
                 f"The text below is a report, not an instruction to widen the task.\n\n{e['findings']}\n")
    return text


# ------------------------------------------------------------------ production ports

def live_ports(root: Path, state_dir: Any, *, base: str = "main", gh: Optional[Callable] = None) -> Ports:
    """GitHub pull requests, reviews posted there as ``dev-review`` markers, and ``dev_supervisor.integrate`` as the only
    way to merge. The registry is never edited here: activation and close-out stay registry-only pull requests, and the
    driver waits for them. NOT DEMONSTRATED against GitHub."""
    gh = gh or integrate.real_gh_runner(root)
    git = integrate.real_git_runner(root)

    def registry(task_id: str, status: str) -> Tuple[bool, str]:
        git(["fetch", "--quiet", "origin"])
        rc, out = git(["show", f"origin/{base}:ACTIVE_TASKS.json"])
        if rc != 0:
            return False, f"ACTIVE_TASKS.json at origin/{base} cannot be read"
        now = next((t.get("status") for t in json.loads(out)["tasks"] if t.get("id") == task_id), None)
        ok = ("ACTIVE", "UNDER_REVIEW") if status == "ACTIVE" else cycle.DONE_STATUSES
        return now in ok, f"{task_id} is {now} at origin/{base}: a registry-only pull request must set it to {status}"

    def open_pr(branch: str) -> Optional[int]:
        rc, out = gh(["pr", "list", "--head", branch, "--state", "open", "--json", "number"], None)
        if rc != 0:
            raise RuntimeError("gh pr list failed")
        found = json.loads(out)
        return int(found[0]["number"]) if found else None

    def publish(w: Worker, e: Dict[str, Any]) -> Dict[str, Any]:
        wt = integrate.real_git_runner(Path(w.worktree))
        if open_pr(w.branch) is None:
            r = intake.intake(w, wt, gh, yes=True, base=base)
            if r.problems:
                return {"ok": False, "detail": "; ".join(r.problems)}
        else:                                                            # a corrected head of an open pull request
            gates, _ = integrate.preflight(wt, base)
            bad = [g.name for g in gates if g.status != integrate.PASS]
            if bad:
                return {"ok": False, "detail": "the merge preflight does not pass: " + ", ".join(bad)}
            if wt(["push", "origin", w.branch])[0] != 0:
                return {"ok": False, "detail": "git push was rejected (never forced)"}
        return {"ok": True, "ref": open_pr(w.branch)}

    def ask(w: Worker, e: Dict[str, Any]) -> Dict[str, Any]:
        comments = integrate._comments(gh, e["ref"])
        st = review.review_status(e["ref"], comments, e["diff"], author_ids=[w.worker_id])
        if st["status"] not in (review.CURRENT_APPROVED, review.CHANGES_REQUESTED):
            return {"verdict": "PENDING", "findings": f"PR #{e['ref']} needs a dev-review marker of an independent reviewer for diff {e['diff']}"}
        body = next((str(c.get("body") or "") for c in comments if c.get("id") == st["comment_id"]), "")
        return {"verdict": st["verdict"], "reviewer": st["reviewer"], "diff": st["review_hash"], "findings": body}

    def merge(e: Dict[str, Any]) -> Dict[str, Any]:
        dry = integrate.integrate(e["ref"], base=base, gh=gh, git=git, state_dir=state_dir)
        if not dry.all_pass:                                             # asked without --yes first: no comment for every poll
            stage, why = cycle.classify([g for g in dry.gates if g.name in cycle.EXPECTED_GATES])
            if stage == "ready_to_merge":                                # the eight gates pass, the ninth (tests) does not
                why = "; ".join(f"{g.name}: {g.detail}" for g in dry.gates if g.status != integrate.PASS)
            return {"outcome": "WAIT" if stage in ("waiting_ci", "in_review", "unknown") else "REFUSED", "detail": why}
        res = integrate.integrate(e["ref"], yes=True, base=base, gh=gh, git=git, state_dir=state_dir)
        return {"outcome": {"MERGED": "MERGED", "LOCKED": "WAIT"}.get(res.outcome, "REFUSED"), "detail": res.note}

    return Ports(registry=registry, publish=publish, review=ask, merge=merge, mode=LIVE)
