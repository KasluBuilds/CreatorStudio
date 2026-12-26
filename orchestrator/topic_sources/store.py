"""What was seen when: two append-only files of JSON lines, `items.jsonl` and `runs.jsonl`, in one folder.

Every write happens under a lock of the operating system, which ends with the process that held it. A line cut off by a crash is
skipped and counted; the next write starts on a new line.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import time
from pathlib import Path

from .feeds import item_id, keys

LOCK_WAIT_S = 15.0


def moment(value: str | dt.date | dt.datetime, end: bool = False) -> dt.datetime:
    """A point in time in UTC. A day alone is its beginning, or its end when `end`."""
    if isinstance(value, str):
        value = dt.date.fromisoformat(value) if len(value) == 10 else dt.datetime.fromisoformat(value)
    if not isinstance(value, dt.datetime):
        value = dt.datetime.combine(value, dt.time.max if end else dt.time.min)
    return value.astimezone(dt.timezone.utc) if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def iso(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class _Lines:
    """One file. Reads only what was added since the last look."""

    def __init__(self, path: Path):
        self.path, self._at, self._cut, self._broken = path, 0, False, 0

    @property
    def broken(self) -> int:
        return self._broken + self._cut

    def news(self) -> list[dict]:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self._at)
                data = fh.read()
        except FileNotFoundError:
            return []
        whole = data.rfind(b"\n") + 1
        self._at, self._cut, out = self._at + whole, whole < len(data), []
        for line in data[:whole].split(b"\n")[:-1]:
            try:
                d = json.loads(line)
                if not isinstance(d, dict):
                    raise ValueError
                moment(d["at"])
                out.append(d)
            except (ValueError, KeyError, TypeError, RecursionError):
                self._broken += 1
        return out

    def write(self, records: list[dict]) -> None:
        """Only under the lock and right after `news()`."""
        if records:
            data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records).encode("utf-8", "replace")
            with open(self.path, "ab") as fh:
                fh.write((b"\n" if self._cut else b"") + data)
                fh.flush()
                os.fsync(fh.fileno())


class Store:
    def __init__(self, folder: str | os.PathLike):
        self.folder = Path(folder)
        self._items, self._runs = _Lines(self.folder / "items.jsonl"), _Lines(self.folder / "runs.jsonl")
        self._seen: dict[str, list[dict]] = {}        # item id -> its records, oldest first
        self._by_key: dict[str, str] = {}
        self._log: list[dict] = []

    # -------------------------------------------------------------- reading
    @property
    def broken_lines(self) -> int:
        """Lines that could not be read (a crash cut them off, or something else wrote into the file)."""
        self._look()
        return self._items.broken + self._runs.broken

    def _look(self) -> None:
        for r in self._items.news():
            item = r.get("item")
            try:
                r["signals"]
                if item is not None:
                    found = keys(item)
                    self._seen.setdefault(item["id"], []).append(r)
                    for k in found:
                        self._by_key.setdefault(k, item["id"])
                else:
                    self._seen[r["id"]].append(r)
            except (KeyError, TypeError, AttributeError):
                self._items._broken += 1
        for r in self._runs.news():
            if {"record", "run_id", "at"} <= r.keys() and (r["record"] != "result" or {"source", "state", "reason", "items", "new_items", "asked"} <= r.keys()):
                self._log.append(r)
            else:
                self._runs._broken += 1

    def items(self, since=None, until=None) -> list[dict]:
        """Every item as it was last seen, with `first_seen` and `last_seen`. `until`: as things stood then; `since`: only what was
        seen again after it. Newest first. `signals` are those of the last sight, so they belong to `collected_at`, and are empty when
        it had none; older ones are in `observations`."""
        self._look()
        low, high, out = since and moment(since), until and moment(until, end=True), []
        for records in self._seen.values():
            records = [r for r in records if not high or moment(r["at"]) <= high]
            if not records or low and moment(records[-1]["at"]) < low:
                continue
            newest = next(r["item"] for r in reversed(records) if "item" in r)
            out.append({**newest, "collected_at": records[-1]["at"], "signals": records[-1]["signals"],
                        "first_seen": records[0]["at"], "last_seen": records[-1]["at"]})
        return sorted(out, key=lambda x: (x["last_seen"], x["first_seen"], x["id"]), reverse=True)

    def observations(self, item_id: str) -> list[dict]:
        self._look()
        return [{"at": r["at"], "signals": r["signals"]} for r in self._seen.get(item_id, [])]

    def runs(self) -> list[dict]:
        """Oldest first. A run that was cut off has `finished_at` null; a source it was asking then is missing."""
        self._look()
        out: dict[str, dict] = {}
        for r in self._log:
            run = out.setdefault(r.get("run_id", ""), {"run_id": r.get("run_id", ""), "started_at": r["at"], "finished_at": None, "sources": {}})
            if r.get("record") == "result":
                run["sources"][r["source"]] = {"state": r["state"], "reason": r["reason"], "items": r["items"], "new_items": r["new_items"],
                                               "asked": r["asked"], "at": r["at"], "problems": r.get("problems", {})}
            elif r.get("record") == "end":
                run["finished_at"] = r["at"]
        return list(out.values())

    def results(self, source: str) -> list[dict]:
        """The results of this source, oldest first, only those for which it was really asked."""
        self._look()
        return [r for r in self._log if r.get("record") == "result" and r.get("source") == source and r.get("asked")]

    def last_asked(self, source: str) -> str | None:
        self._look()
        return next((r["at"] for r in reversed(self._log) if r.get("record") == "ask" and r.get("source") == source), None)

    # -------------------------------------------------------------- writing
    @contextlib.contextmanager
    def _alone(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "store.lock", "a+b") as fh:
            _lock(fh)
            try:
                self._look()
                yield
            finally:
                _unlock(fh)

    def log(self, record: str, run_id: str, now: dt.datetime, **more) -> None:
        with self._alone():
            self._runs.write([{"record": record, "run_id": run_id, "at": iso(now), **more}])

    def claim(self, source: str, min_interval_s: float, run_id: str, now: dt.datetime) -> dt.datetime | None:
        """Notes that the source is asked now and returns None; or returns when it may be asked again. Two runs cannot both get it."""
        with self._alone():
            last = self.last_asked(source)
            wish = next((r.get("not_before") for r in reversed(self.results(source))), None)
            if last and moment(last) <= now:                       # a clock that was set back must not block for ever
                due = max(moment(last) + dt.timedelta(seconds=min_interval_s), moment(wish) if wish else moment(last))
                if now < due:
                    return due
            self._runs.write([{"record": "ask", "run_id": run_id, "at": iso(now), "source": source}])
        return None

    def add(self, items: list[dict], now: dt.datetime) -> int:
        """Remembers this sight of the items and returns how many were never seen before, in any source."""
        new, records, at = 0, [], iso(now)
        with self._alone():
            known, by_key = {i: rs[-1] for i, rs in self._seen.items()}, dict(self._by_key)
            for item in items:
                mine = keys(item)
                found = next((by_key[k] for k in mine if k in by_key), None)
                if found is None and item["id"] in known:                 # one guid for several stories, and no address
                    item = {**item, "id": item_id(item["source"], item["provenance"]["guid"] + item["title"])}
                if found is None:
                    new += 1
                    record = {"at": at, "signals": item["signals"], "item": item}
                else:
                    old = next((r["item"] for r in reversed(self._seen.get(found, [])) if "item" in r), None) or known[found]["item"]
                    same = {**item, "id": found, "collected_at": old["collected_at"], "signals": old["signals"]} == old
                    if same or old["source"] != item["source"]:
                        record = {"at": at, "id": found, "signals": item["signals"], "source": item["source"]}
                    else:
                        record = {"at": at, "signals": item["signals"], "item": {**item, "id": found}}
                records.append(record)
                if "item" in record:
                    known[record["item"]["id"]] = record
                    for k in mine:
                        by_key.setdefault(k, record["item"]["id"])
            self._items.write(records)
        return new


def _lock(fh) -> None:
    end = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() > end:
                raise TimeoutError("the store is in use by another run") from None
            time.sleep(0.02)


def _unlock(fh) -> None:
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_UN)
