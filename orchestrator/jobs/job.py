"""One job: the recorded facts of one project folder, and the one status they add up to."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from creator_state import recovery, schema
from creator_state.project import Project, StateError
from creator_state.schema import COMPLETED, DONE_STATUSES, FAILED, IN_PROGRESS, OP_STARTED, PENDING

from .files import Reader, StateBusy, run_lock
from .text import clean

STATUSES = ("running", "waiting", "failed", "interrupted", "damaged", "not_started", "completed")       # also the order of the list
RUN_LOCK = ".production.lock"
LOG_BYTES = 1_000_000
SHOWN = {"outputs": 60, "warnings": 20, "history": 15, "log": 15}
_QUESTION = re.compile(r"needs input: ([A-Z0-9_]+): (.*)\. Next: (.*)", re.S)
_STOPPED_BY_HAND = "interrupted by the operator"


def _time(value: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t if t.tzinfo else None
    except (AttributeError, ValueError):
        return None


def _seconds(a: Any, b: Any) -> float | None:
    a, b = _time(a), _time(b)
    return (b - a).total_seconds() if a and b and b >= a else None


def _run(slug: str) -> str:
    return f"python -B -m production run {slug}"


def _stage(sid: str, st: dict, now: str, running: bool) -> dict:
    """`duration_s` is the newest attempt, `total_s` all attempts whose end is known."""
    begun, spans, started, fails, again = None, [], None, 0, 0
    for h in st.get("history", ()):
        if h["event"] in ("started", "resumed"):
            begun = started = h["at"]
            again += h["event"] == "resumed"
        elif h["event"] in ("completed", "failed", "skipped"):
            fails += h["event"] == "failed"
            if begun:
                spans.append(_seconds(begun, h["at"]))
            begun = None
    if running and begun:
        spans.append(_seconds(begun, now))
    known = [s for s in spans if s is not None]
    pending = st["status"] == PENDING
    return {"id": sid, "title": schema.STAGE_TITLES.get(sid, sid), "status": st["status"], "started_at": None if pending else started,
            "finished_at": st.get("completed_at"), "duration_s": spans[-1] if spans and not pending and (running or not begun) else None,
            "total_s": sum(known) if known else None, "attempts": st.get("attempts", 0), "failures": fails, "retries": again}


def _events(folder: Path, reader: Reader) -> tuple[list[dict], bool]:
    """The end of the event log, oldest first, and whether earlier events were left out."""
    path = folder / "logs" / "activity.jsonl"
    try:
        size, data = path.stat().st_size, reader.read(path, LOG_BYTES)
    except OSError:
        return [], False
    out = []
    for line in data.split(b"\n"):
        try:
            e = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(e, dict):
            out.append(e)
    return out, size > len(data)


def _outputs(folder: Path, state: dict) -> tuple[list[dict], int]:
    rows = []
    for sid in state["stage_order"]:
        for o in state["stages"][sid]["outputs"]:
            p = folder / o["path"]
            try:
                now = p.stat().st_size if p.is_file() else None
            except OSError:
                now = None
            there = p.exists()
            rows.append({"stage": sid, "path": clean(o["path"], folder, words=True), "kind": o.get("kind"), "size": o.get("size"), "exists": there,
                         "changed": there and now is not None and now != o.get("size"),       # by size; content is not hashed here
                         "deliverable": sid in ("long_form_delivery", "short_form") and p.suffix.lower() == ".mp4" or o["path"] == "REPORT.md"})
    rows.sort(key=lambda r: (not r["deliverable"], r["exists"]))        # what matters first, so a cut list still shows it
    return rows[:SHOWN["outputs"]], max(0, len(rows) - SHOWN["outputs"])


def _quality(folder: Path, state: dict, stages: dict, reader: Reader, running: bool) -> list[dict]:
    def busy(stage: str) -> bool:           # a run may replace or move the results of a stage that is not finished: an open file would stop it
        return running and state["stages"][stage]["status"] != COMPLETED

    def row(what: str, stage: str, rel: str) -> None:
        if busy(stage):
            return
        try:
            made = (folder / rel).stat().st_mtime
            q = json.loads(reader.read(folder / rel))
            verdict, issues, person = q["verdict"], Counter(str(i["severity"]) for i in q["issues"]), len(q["human_review"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            out.append({"what": what, "verdict": "unreadable", "issues": {}, "for_a_person": None, "file": rel, "current": False})
            return
        s, begun = state["stages"][stage]["status"], _time(stages[stage]["started_at"])
        current = s == COMPLETED or (s == FAILED and begun is not None and made >= begun.timestamp() - 1)
        out.append({"what": what, "verdict": clean(verdict, folder, limit=40), "issues": dict(issues), "for_a_person": person, "file": rel, "current": current})
    out: list[dict] = []
    row("review copy", "review_iteration", "qc/review_qc.json")
    row("long form", "long_form_delivery", "qc/final_qc.json")
    try:
        index = {"delivered": [], "failed": []} if busy("short_form") else json.loads(reader.read(folder / "short_form" / "shorts.json"))
        ids = [str(x["concept_id"]) for x in [*index["delivered"], *index["failed"]]]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        ids = []
    for i in ids[:20]:
        if re.fullmatch(r"[\w-]+", i):
            row(f"short {i}", "short_form", f"short_form/{i}/qc.json")
    return out


def _costs(folder: Path, prices) -> dict | None:
    file = folder / "costs" / "ledger.jsonl"
    if not file.is_file():
        return None
    try:
        from costs import Ledger, summarize
    except ImportError:
        lines = [x for x in file.read_bytes().split(b"\n") if x.strip()]
        good = 0
        for x in lines:
            try:
                good += isinstance(json.loads(x), dict)
            except (ValueError, RecursionError):
                pass
        return {"entries": good, "damaged_lines": len(lines) - good, "summary": None, "reason": "the package costs is not installed here, so nothing is added up"}
    try:
        entries, problems = Ledger(file).read()
        total = summarize(entries, prices)["total"]
    except Exception as exc:  # noqa: BLE001 - costs must not take the job off the list
        return {"entries": None, "damaged_lines": None, "summary": None, "reason": f"the ledger could not be added up ({type(exc).__name__})"}
    return {"entries": len(entries), "damaged_lines": len(problems), "reason": "" if prices else "no price list was given, so there is no estimate",
            "summary": {k: total.get(k) for k in ("calls", "retries", "retry_share", "local_runs", "failed", "fallbacks", "tokens", "wall_s",
                                                  "estimated", "estimated_local", "charged", "charge_not_reported", "unknown")}}


def _damaged(folder: Path, reason: str, updated: str | None = None) -> dict:
    slug, info = folder.name, None
    try:
        info, _ = Project(folder).load_checkpoint_state()
    except Exception:  # noqa: BLE001 - the reason above is what matters
        pass
    how = f"python -m creator_state recover {slug}" if info else f"look into the folder Projects/{slug}: no checkpoint can be restored"
    return {"slug": slug, "title": slug, "status": "damaged", "reason": clean(reason, folder), "updated_at": updated, "next": [how],
            "checkpoint": {"at": info["created_at"], "reason": info["reason"]} if info else None}


def read_job(folder: Path, reader: Reader | None = None, now: datetime | None = None, prices=None) -> dict:
    """Never raises for a bad project: whatever cannot be understood makes the job `damaged`, with the reason."""
    reader, folder = reader or Reader(), Path(folder).resolve()
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        try:
            state = json.loads(reader.read_state(folder).decode("utf-8"))
        except FileNotFoundError:
            return _damaged(folder, "project_state.json is missing")
        except StateBusy:
            return _damaged(folder, "project_state.json is being written, or a writer has just crashed; look again in two minutes")
        except OSError as exc:
            return _damaged(folder, f"project_state.json cannot be read ({type(exc).__name__})")
        except (ValueError, RecursionError) as exc:
            return _damaged(folder, f"project_state.json is not valid JSON: {exc}")
        try:
            problems = schema.validate_state(schema.migrate(state) if isinstance(state, dict) else state)
        except ValueError as exc:
            problems = [str(exc)]
        if problems:
            return _damaged(folder, "project_state.json: " + "; ".join(problems))
        return _job(folder, state, reader, now.strftime("%Y-%m-%dT%H:%M:%SZ"), prices)
    except Exception as exc:  # noqa: BLE001 - one bad project must not hide the others
        return _damaged(folder, f"the recorded state has unexpected content ({type(exc).__name__}: {exc})")


def _job(folder: Path, state: dict, reader: Reader, now: str, prices) -> dict:
    slug, order, sts = folder.name, state["stage_order"], state["stages"]
    lock = run_lock(folder / RUN_LOCK, reader)
    running = bool(lock and lock["alive"])
    checkpoint, _ = Project(folder).load_checkpoint_state()
    audit = recovery.analyze_state(state, folder, deep=False, checkpoint_info=checkpoint)
    stages = {s: _stage(s, sts[s], now, running and sts[s]["status"] == IN_PROGRESS) for s in order}
    finished = sum(sts[s]["status"] in DONE_STATUSES for s in order)
    current = next((s for s in order if sts[s]["status"] == IN_PROGRESS), None) or schema.first_unfinished(state)
    open_errors = [e for e in state["errors"] if not e["resolved"]]

    def say(text, **kw):
        return clean(text, folder, **kw)

    questions, failed, approvals, by_hand = [], [], [], False
    for s in order:
        if sts[s]["status"] != FAILED or running:       # a run that is going on is already trying again
            continue
        e = next((e for e in reversed(open_errors) if e["stage"] == s and e["kind"] == "stage_failed"), None)
        message = e["message"] if e else "no message was recorded"
        if q := _QUESTION.fullmatch(message):
            questions.append({"stage": s, "code": q[1], "message": say(q[2], words=True, limit=2000), "next": say(q[3], words=True, limit=1000), "at": e["at"]})
        elif message == _STOPPED_BY_HAND:
            by_hand = True
        else:
            failed.append({"stage": s, "message": say(message, limit=1000), "at": e["at"] if e else None})
    for s in order:
        for op_id, op in sts[s]["operations"].items():
            if op["status"] == OP_STARTED and op["destructive"] and not running:
                approvals.append({"stage": s, "what": say(f"{op['description']}: it was started and never confirmed. Look at the real result; do not repeat it."),
                                  "next": f"python -m creator_state resolve-op {slug} {s} {op_id} --applied yes|no --note \"what you checked\""})
    critical = [f for f in audit["findings"] if f["severity"] == "critical"]
    if audit["resume"]["blocking"] and not approvals and not running:           # the next run would refuse to start for this reason
        questions.insert(0, {"stage": audit["resume"]["stage"], "code": critical[0]["code"] if critical else audit["resume"]["action"].upper(),
                             "message": say(critical[0]["message"] if critical else audit["resume"]["reason"]), "next": f"python -m creator_state resume {slug}", "at": None})

    active = any(sts[s]["status"] == IN_PROGRESS for s in order)
    left_lock = lock is not None and not running
    if running:
        status, reason = "running", f"a production run holds this project since {lock['since']}"
    elif approvals or questions:
        status, reason = "waiting", "a person has to answer or check something"
    elif failed:
        status, reason = "failed", f"{failed[0]['stage']} failed"
    elif finished == len(order):
        status, reason = "completed", "every stage is completed or skipped"
    elif active or by_hand or left_lock:
        status = "interrupted"
        reason = ("stopped by hand" if by_hand else f"{current} was started and never finished; " + (lock["why"] if left_lock else "no production run is active")
                  if active else lock["why"] if left_lock else "stopped by hand")
    elif not finished and not any(sts[s].get("attempts") for s in order):
        status, reason = "not_started", "no stage has been started"
    else:
        status, reason = "waiting", f"nothing is running; the next stage is {current}"
        questions.append({"stage": current, "code": "READY_TO_CONTINUE", "message": "The job stopped between two stages. It goes on when somebody starts it.", "next": _run(slug), "at": None})

    steps = [x["next"] for x in [*approvals, *questions]]
    if status == "not_started":
        steps.append(f"python -B -m production start <folder> --project {slug}")
    elif status not in ("running", "completed"):
        steps.append(_run(slug))

    ops = [{"stage": s, "what": say(op["description"]), "since": op["started_at"], "attempts": op.get("attempts", 1)}
           for s in order for op in sts[s]["operations"].values() if op["status"] == OP_STARTED]
    events, cut = _events(folder, reader)
    outputs, more_outputs = _outputs(folder, state)
    warnings = [say(f"{f['code']}: {f['message']}") for f in critical]
    warnings += [say(f"{e['id']} ({e['stage'] or 'project'}): {e['message']}") for e in open_errors if e["kind"] != "stage_failed"]
    from_log: dict[str, list] = {}
    for e in events:            # as in REPORT.md: only the newest attempt of each stage
        if e.get("kind") in ("stage.started", "stage.resumed", "stage.reopened"):
            from_log[str(e.get("stage"))] = []
        elif e.get("kind") == "production.warning":
            from_log.setdefault(str(e.get("stage")), []).append(say(e.get("message")))
    warnings = list(dict.fromkeys(warnings + [w for s in order for w in from_log.get(s, ())]))
    history = sorted(({"at": h["at"], "stage": s, "event": h["event"], "detail": say(h.get("reason"))} for s in order for h in sts[s].get("history", ())),
                     key=lambda h: h["at"])
    return {
        "slug": slug, "title": say(state["title"], words=True, limit=200), "status": status, "reason": say(reason), "created_at": state["created_at"], "updated_at": state["updated_at"],
        "current_stage": current, "running_since": lock["since"] if running else None,
        "progress": {"done": finished, "total": len(order), "unit": "stages"},          # stages differ a lot in length: this is not time
        "stages": list(stages.values()), "operation": ops[-1] if ops else None,
        "attempts": sum(x["attempts"] for x in stages.values()), "retries": sum(x["retries"] for x in stages.values()),
        "questions": questions, "approvals": approvals, "failed": failed, "next": list(dict.fromkeys(steps)),
        "outputs": outputs, "outputs_left_out": more_outputs, "quality": _quality(folder, state, stages, reader, running),
        "warnings": warnings[:SHOWN["warnings"]], "warnings_left_out": max(0, len(warnings) - SHOWN["warnings"]), "log_cut": cut,
        "history": history[-SHOWN["history"]:],
        "log": [{"at": e.get("ts") if isinstance(e.get("ts"), str) else None, "level": say(e.get("level"), limit=10), "kind": say(e.get("kind"), limit=60),
                 "stage": say(e.get("stage"), limit=60), "message": say(e.get("message"), limit=300)} for e in events[-SHOWN["log"]:]],
        "costs": _costs(folder, prices)}
