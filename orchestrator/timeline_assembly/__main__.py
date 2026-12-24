"""`python -B -m timeline_assembly plan.json --state-dir D [--live --yes]`, run from orchestrator/.

Without --live it is a dry run: it prints the operations and changes nothing. --live builds the timeline in the running
Resolve through `LiveResolveAdapter`: implemented, NOT TESTED against a live Resolve.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, Optional, Sequence

from edit_plan import EditPlan, PlanSchemaError
from resolve_executor.adapter import ResolveAdapter
from resolve_executor.errors import AdapterError

from . import state
from .assembler import assemble
from .prepare import prepare, problem, source_dirs


def _live() -> ResolveAdapter:
    from resolve_executor.live import LiveResolveAdapter      # only a live run needs the bridge client
    return LiveResolveAdapter.connect()


def _emit(data: dict[str, Any], code: int) -> int:
    print(json.dumps(data, indent=2, default=str))
    return code


def _load(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: Optional[Sequence[str]] = None, *, connect: Callable[[], ResolveAdapter] = _live) -> int:
    """Exit code 0: dry run possible / assembled. 1: refused, failed, blocked or different. 2: wrong usage."""
    ap = argparse.ArgumentParser(prog="timeline_assembly", description=__doc__.split("\n\n")[1])
    ap.add_argument("plan", help="edit plan (JSON)")
    ap.add_argument("--state-dir", required=True, help="one directory per plan; holds the journal and the report")
    ap.add_argument("--project", help="name of the open Resolve project (default: the plan's project_slug)")
    ap.add_argument("--create-project", action="store_true", help="create the project; refused if the name exists")
    ap.add_argument("--media-root", action="append", default=[], help="directory media may come from (repeatable)")
    ap.add_argument("--output-root", action="append", default=[], help="directory exports may go to (repeatable)")
    ap.add_argument("--transcript", help="transcript (JSON) that captions are checked against")
    ap.add_argument("--live", action="store_true", help="build it in the running Resolve (NOT TESTED)")
    ap.add_argument("--yes", action="store_true", help="required with --live")
    a = ap.parse_args(argv)
    if a.live and not (a.yes and a.media_root):
        ap.error("--live changes the open Resolve project: it needs --yes and at least one --media-root")
    try:
        plan = EditPlan.from_dict(_load(a.plan))
        transcript = _load(a.transcript) if a.transcript else None
    except PlanSchemaError as exc:
        return _emit({"status": "refused", "problems": [problem(exc.code, exc.message, exc.path or "/")]}, 1)
    except (OSError, ValueError) as exc:
        return _emit({"status": "refused", "problems": [problem("INPUT_UNREADABLE", f"{type(exc).__name__}: {exc}")]}, 1)
    options = {"project_name": a.project or plan.meta.project_slug, "output_roots": a.output_root,
               "transcript": transcript, "create_project": a.create_project}

    if a.live:
        try:
            adapter = connect()
        except AdapterError as exc:
            return _emit({"status": "refused", "problems": [problem("RESOLVE_UNREACHABLE", str(exc))],
                          "recovery": exc.recovery}, 1)
        result = assemble(plan, adapter, state_dir=a.state_dir, media_roots=a.media_root, **options)
        return _emit(result.to_dict(), 0 if result.ok else 1)

    prep, problems = prepare(plan, media_roots=a.media_root or source_dirs(plan), **options)
    if prep is not None:
        try:
            state.check_location(a.state_dir, prep.policy.allowed_media_roots)
            state.check_binding(a.state_dir, prep.plan_hash, prep.project_name)
        except state.StateError as exc:
            problems = [problem(exc.code, exc.message)]
    if prep is None or problems:
        return _emit({"status": "refused", "problems": problems}, 1)
    return _emit({"status": "dry_run", "plan_hash": prep.plan_hash, "project": prep.project_name,
                  "operations": [{"group": s.group, "item": s.item, "request": s.op.to_dict()} for s in prep.steps],
                  "renders": [s.op.to_dict() for s in prep.renders], "notices": list(prep.notices)}, 0)


if __name__ == "__main__":
    sys.exit(main())
