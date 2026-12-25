"""Which source works, told only from what happened when it was asked."""
from __future__ import annotations

from typing import Iterable

from .registry import ACCESS
from .store import Store

LOOK_BACK = 5                       # so many last results decide
WORKED = ("operational", "degraded")


def health(store: Store, sources: Iterable[dict]) -> dict[str, dict]:
    """source id -> state, reason, last_asked, last_success (it delivered at least one item), items (of the last result)."""
    out = {}
    for s in sources:
        results = store.results(s["id"])
        last = results[-1] if results else None
        good = next((r["at"] for r in reversed(results) if r["state"] in WORKED and r["items"]), None)
        if ACCESS[s["access"]]:
            state, reason = ACCESS[s["access"]], s["why"]
        elif not last:
            state, reason = "not_tested", "never asked with this store" + ("" if s["enabled"] else "; turned off")
        else:
            state, reason = last["state"], last["reason"]
            recent = results[-LOOK_BACK:]
            failed = [r for r in recent if r["state"] not in WORKED]
            if state in WORKED and failed:
                state, reason = "degraded", f"{reason}; {len(failed)} of the last {len(recent)} attempts failed, the latest with: {failed[-1]['reason']}"
        out[s["id"]] = {"state": state, "reason": reason, "last_asked": last and last["at"], "last_success": good, "items": last["items"] if last else 0}
    return out
