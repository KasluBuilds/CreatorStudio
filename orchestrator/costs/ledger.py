"""The ledger: one JSON object per line, only ever added to. What nobody reported stays null; it is never written as 0."""
from __future__ import annotations

import contextlib
import json
import os
import re
import time as clock
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from creator_state.redact import redact_text
from creator_state.util import FileLock

KINDS = ("api_call", "local_compute", "service_call", "storage")
OUTCOMES = ("ok", "failed", "interrupted")
TOKENS = ("input_tokens", "output_tokens", "cached_tokens", "cache_write_tokens")
LARGEST = 10**12
_TEXTS = {"id": 160, "job": 100, "stage": 60, "provider": 80, "model": 120, "retry_of": 160, "fallback_from": 200, "note": 200}
FIELDS = ("id", "time", "job", "stage", "kind", "provider", "model", *TOKENS, "calls", "attempt", "retry_of", "fallback_from",
          "duration_s", "charged", "currency", "outcome", "note")
_KEY_SHAPE = re.compile(r"(?=[A-Za-z_]*\d)(?=[\d_]*[A-Za-z])[A-Za-z0-9_]{32,}"      # one long run of letters and digits
                        r"|(?=[A-Za-z_]*[a-z])(?=[A-Za-z_]*[A-Z])[A-Za-z_]{32,}"                    # or of small and capital letters
                        r"|(?<![A-Za-z0-9])(?:hf_|sk-|gsk_|xox[a-z]-|gh[a-z]_|github_pat_|glpat-|AIza|ya29\.)[A-Za-z0-9_-]{16,}"
                        r"|(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}")


class CostError(ValueError):
    pass


def parse_time(value: Any) -> datetime:
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if t.tzinfo is None or not 2000 <= t.year < 3000:
            raise ValueError
        return t.astimezone(timezone.utc)
    except (AttributeError, ValueError, OverflowError) as exc:
        raise CostError("time must be ISO 8601 with a time zone") from exc


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def amount(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= LARGEST:      # refuses NaN too
        raise CostError(f"{name} must be a number from 0 to {LARGEST}")
    return value


def currency(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{3}", value):
        raise CostError("currency must be a three-letter code such as EUR")
    return value


def _text(name: str, value: Any, limit: int) -> None:
    if not isinstance(value, str) or not value.strip():
        raise CostError(f"{name} must be text or left out")
    if len(value) > limit or not value.isprintable():
        raise CostError(f"{name} must be one line of at most {limit} characters; prompts and answers do not belong here")
    if redact_text(value) != value or (name not in ("id", "retry_of") and _KEY_SHAPE.search(value)):
        raise CostError(f"{name} looks like it holds a key or password; nothing was written")       # the value is not repeated


def validated(entry: Mapping[str, Any]) -> dict:
    """The entry with every field present, or CostError. Works for new entries and for lines read back."""
    if not isinstance(entry, Mapping):
        raise CostError("an entry must be an object")
    unknown = sorted(str(k)[:40] for k in set(entry) - set(FIELDS))
    if unknown:
        raise CostError(f"unknown field(s): {', '.join(map(redact_text, unknown))}")
    e = {k: entry.get(k) for k in FIELDS}
    if e["kind"] not in KINDS:
        raise CostError(f"kind must be one of {', '.join(KINDS)}")
    for name, limit in _TEXTS.items():
        if e[name] is not None:
            _text(name, e[name], limit)
    for name in ("id", "job"):
        if e[name] is None:
            raise CostError(f"{name} is missing")
    parse_time(e["time"])
    for name in ("calls", "attempt"):
        e[name] = 1 if e[name] is None else e[name]
    for name in (*TOKENS, "calls", "attempt"):
        v, least = e[name], 1 if name in ("calls", "attempt") else 0
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not least <= v <= LARGEST):
            raise CostError(f"{name} must be a whole number from {least} to {LARGEST}")
    if e["duration_s"] is not None and amount(e["duration_s"], "duration_s") > 366 * 86400:
        raise CostError("duration_s is longer than a year")
    if (e["charged"] is None) != (e["currency"] is None):
        raise CostError("charged and currency belong together")
    if e["charged"] is not None:
        amount(e["charged"], "charged")
        currency(e["currency"])
    if e["outcome"] is not None and e["outcome"] not in OUTCOMES:
        raise CostError(f"outcome must be one of {', '.join(OUTCOMES)}")
    return e


def new_entry(**fields: Any) -> dict:
    """`time` is the start. Without it the entry is taken to have just ended, so it started `duration_s` ago."""
    now = datetime.now(timezone.utc)
    e = {"id": f"c-{uuid.uuid4().hex[:16]}", **fields}
    if e.get("time") is None:
        e["time"] = iso(now)
        e = validated(e)
        e["time"] = iso(now - timedelta(seconds=e["duration_s"] or 0))
    return validated(e)


def ledger_file(project_dir: str | os.PathLike) -> Path:
    return Path(project_dir) / "costs" / "ledger.jsonl"


class Ledger:
    def __init__(self, file: str | os.PathLike):
        self.path = Path(file)

    def read(self) -> tuple[list[dict], list[str]]:
        """(entries, problems), oldest first. A cut-off or damaged line is a problem with its number; the others still count."""
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return [], []
        entries, problems, seen = [], [], set()
        lines = data.split(b"\n")
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                e = validated(json.loads(line.decode("utf-8")))
                if e["id"] in seen:
                    raise CostError(f"the id {e['id']} is already used; not counted twice")
            except (ValueError, RecursionError) as exc:
                cut = n == len(lines) and not isinstance(exc, CostError)        # the last line has no line end and is no JSON
                problems.append(f"line {n} is " + ("cut off (the program stopped while writing)" if cut else
                                                   f"not usable: {exc}" if isinstance(exc, CostError) else "damaged") + "; it is not in the sums")
                continue
            seen.add(e["id"])
            entries.append(e)
        return entries, problems

    def add(self, **fields: Any) -> dict:
        """Write one entry and return it; its `id` is what `retry_of` of a later entry names."""
        e = new_entry(**fields)
        if not self._append([e], check_ids="id" in fields):
            raise CostError(f"an entry with the id {e['id']} exists already")
        return e

    def add_new(self, entries: Iterable[Mapping[str, Any]]) -> tuple[int, int]:
        """For imports: writes the entries whose id is not in the ledger yet. Returns (written, already there)."""
        rows = [new_entry(**e) for e in entries]
        written = self._append(rows, check_ids=True)
        return written, len(rows) - written

    def _append(self, rows: list[dict], check_ids: bool) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock():
            if check_ids:
                known, fresh = {e["id"] for e in self.read()[0]}, []
                for e in rows:
                    if e["id"] not in known:
                        known.add(e["id"])
                        fresh.append(e)
                rows = fresh
            if not rows:
                return 0
            with open(self.path, "a+b") as f:
                end = f.seek(0, os.SEEK_END)
                if end:
                    f.seek(end - 1)
                gap = b"\n" if end and f.read(1) != b"\n" else b""      # keep a cut-off line apart, so it damages nothing else
                f.write(gap + "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in rows).encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
        return len(rows)

    @contextlib.contextmanager
    def _lock(self):
        lock = FileLock(self.path.with_name("ledger.lock"), timeout=15.0, stale_after=10.0)      # an append takes milliseconds
        for left in range(100, -1, -1):
            try:
                lock.__enter__()
                break
            except PermissionError:             # Windows: another writer is just deleting its lock file
                if not left:
                    raise
                clock.sleep(0.02)
        try:
            yield
        finally:
            lock.__exit__()
