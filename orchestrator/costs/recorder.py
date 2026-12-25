"""Records while the pipeline works. A ledger that cannot be written never stops or hides the work; the problem is reported."""
from __future__ import annotations

import contextlib
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

from creator_state.util import LockTimeout

from .ledger import CostError, Ledger, iso, ledger_file, new_entry


class Measure:
    """What the body learns while it runs, for example the token counts of the answer."""

    def __init__(self) -> None:
        self.extra: dict[str, Any] = {}
        self.id: str | None = None          # the written entry, for `retry_of` of the next attempt; None = not written

    def set(self, **fields: Any) -> None:
        self.extra.update(fields)


class Recorder:
    def __init__(self, project_dir: str | os.PathLike, job: str, warn: Callable[[str], None] | None = None):
        self.ledger, self.job, self.problems, self._warn = Ledger(ledger_file(project_dir)), job, [], warn

    def _problem(self, text: str) -> None:
        self.problems.append(text)
        if self._warn:
            self._warn(text)

    @contextlib.contextmanager
    def measure(self, stage: str, *, kind: str, provider: str | None = None, **fields: Any) -> Iterator[Measure]:
        """Times the body and writes one entry, also when the body raises (outcome failed or interrupted; the error passes on).
        A wrong argument here raises before the body starts."""
        base = {"job": self.job, "stage": stage, "kind": kind, "provider": provider, **fields, "time": iso(datetime.now(timezone.utc))}
        new_entry(**base)
        m, began, outcome = Measure(), time.perf_counter(), "ok"
        try:
            yield m
        except Exception:
            outcome = "failed"
            raise
        except BaseException:
            outcome = "interrupted"
            raise
        finally:
            base |= {"duration_s": round(time.perf_counter() - began, 3), "outcome": outcome}
            if outcome != "ok":
                m.extra.pop("outcome", None)        # the body said how it went before it broke
            try:
                try:
                    entry = new_entry(**{**base, **m.extra})
                except (CostError, TypeError) as exc:
                    self._problem(f"cost entry for {stage}: {exc}; written without what the call reported")
                    entry = new_entry(**base)
                m.id = self.ledger.add(**entry)["id"]
            except (CostError, OSError, LockTimeout) as exc:
                self._problem(f"cost entry for {stage} was not written: {exc}")
