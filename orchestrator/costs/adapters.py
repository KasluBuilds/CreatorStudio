"""Entries from records that exist already. Both functions only read; `Ledger.add_new` writes, and importing twice adds nothing."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from .ledger import CostError, iso, parse_time

_ENDS = {"stage.completed": "ok", "stage.skipped": "ok", "stage.failed": "failed"}
_USAGE = {"input_tokens": "input_tokens", "output_tokens": "output_tokens", "cache_read_input_tokens": "cached_tokens",
          "cache_creation_input_tokens": "cache_write_tokens"}


def _objects(lines: Iterable[Any]) -> tuple[list[Mapping], int]:
    out, bad = [], 0
    for x in lines:
        if isinstance(x, (str, bytes)):
            if not x.strip():
                continue
            try:
                x = json.loads(x)
            except (ValueError, RecursionError):
                x = None
        if isinstance(x, Mapping):
            out.append(x)
        else:
            bad += 1
    return out, bad


def _split(file: str | os.PathLike) -> list[bytes]:
    return Path(file).read_bytes().split(b"\n")


def stage_entries(project_dir: str | os.PathLike, job: str | None = None) -> tuple[list[dict], list[str]]:
    """One local_compute entry for every attempt of every stage in the project's event log (to the second). An attempt that was
    never closed but followed by another one is `interrupted` with an unknown duration; the attempt still open is left out."""
    project_dir = Path(project_dir)
    try:
        events, bad = _objects(_split(project_dir / "logs" / "activity.jsonl"))
    except FileNotFoundError:
        return [], ["the project has no event log"]
    problems = [f"{bad} damaged line(s) in the event log were passed over"] if bad else []
    out, begun, attempts = [], {}, {}

    def close(stage, outcome, end=None):
        start, n = begun.pop(stage)
        seconds = None if end is None else (end - start).total_seconds()
        if seconds is not None and seconds < 0:
            problems.append(f"{stage}, attempt {n}: ends before it starts; duration unknown")
            seconds = None
        out.append({"id": f"stage:{stage}:{n}:{iso(start)}", "time": iso(start), "job": job or project_dir.resolve().name, "stage": stage,
                    "kind": "local_compute", "attempt": n, "duration_s": seconds, "outcome": outcome, "note": "whole stage, from the event log"})
    for e in events:
        kind, stage = e.get("kind"), e.get("stage")
        if not isinstance(stage, str) or kind not in ("stage.started", "stage.resumed", *_ENDS):
            continue
        try:
            at = parse_time(e.get("ts"))
        except CostError:
            problems.append(f"{stage}: an event without a usable time was passed over")
            continue
        if kind in _ENDS:
            if stage in begun:
                close(stage, _ENDS[kind], at)
        else:
            if stage in begun:
                close(stage, "interrupted")
            attempts[stage] = attempts.get(stage, 0) + 1
            begun[stage] = (at, attempts[stage])
    return out, problems


def claude_entries(source: str | os.PathLike | Iterable[Any], *, job: str, stage: str | None, provider: str,
                   at: str | None = None) -> tuple[list[dict], list[str]]:
    """One api_call entry per assistant message of a Claude Code transcript or stream-json file (or of its lines or objects).
    Only counts, ids, times and the model are taken, never text. `at` is the time for lines that carry none (stream-json).

    A message is written in several lines that repeat its usage, so lines are joined by message id. Until a line has a stop_reason
    the output count is not final; then the output tokens stay unknown."""
    records, bad = _objects(_split(source) if isinstance(source, (str, os.PathLike)) else source)
    problems = [f"{bad} damaged line(s) were passed over"] if bad else []
    found: dict[str, dict] = {}
    nameless = untimed = 0
    searches: dict[str, int] = {}
    for r in records:
        msg = r.get("message")
        if r.get("type") != "assistant" or not isinstance(msg, Mapping) or not isinstance(msg.get("usage"), Mapping) or msg.get("model") == "<synthetic>":
            continue
        if not isinstance(msg.get("id"), str) or not msg["id"]:
            nameless += 1
            continue
        when = r.get("timestamp") or at
        if when is None:
            untimed += 1
            continue
        e = found.setdefault(msg["id"], {"id": f"claude:{msg['id']}", "time": when, "job": job, "stage": stage, "kind": "api_call", "provider": provider,
                                         "model": msg.get("model"), "done": False, **dict.fromkeys(_USAGE.values())})
        e["done"] = e["done"] or msg.get("stop_reason") is not None
        tools = msg["usage"].get("server_tool_use")
        n = tools.get("web_search_requests") if isinstance(tools, Mapping) else None
        if isinstance(n, int) and n > 0:
            searches[msg["id"]] = max(n, searches.get(msg["id"], 0))
        for theirs, ours in _USAGE.items():
            n = msg["usage"].get(theirs)
            if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
                e[ours] = max(n, e[ours] or 0)
    for e in found.values():
        if not e.pop("done"):
            e["output_tokens"] = None
    problems += [f"{nameless} message(s) without an id were passed over"] if nameless else []
    problems += [f"{untimed} line(s) without a time were passed over; give a time"] if untimed else []
    problems += [f"{sum(searches.values())} web search(es) of the provider are not in the ledger; they may cost extra"] if searches else []
    return list(found.values()), problems
