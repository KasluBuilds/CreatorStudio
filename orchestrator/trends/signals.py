"""One measured signal, and the rule that turns its daily numbers into a direction."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import asdict, dataclass
from statistics import median
from typing import Sequence

RISING, STEADY, FALLING, TOO_LITTLE, UNAVAILABLE = "rising", "steady", "falling", "too_little", "unavailable"
RECENT_DAYS, BEFORE_DAYS = 7, 28            # whole weeks, so that weekends weigh the same on both sides
MIN_RECENT_DAYS, MIN_BEFORE_DAYS = 6, 24    # days with a number
MIN_TOTAL = 50                              # counted in both periods together
UP, DOWN = 1.25, 0.8                        # PROPOSED: from a quarter more, or a fifth less
RULE = (f"counted per day (news: as a share of all articles that were watched), the last {RECENT_DAYS} days with numbers against the {BEFORE_DAYS} days before; rising from +25 %, falling from -20 %, when the median day moved as far too; too little when both periods "
        f"together count fewer than {MIN_TOTAL}, when days are missing, or when chance alone could explain the difference")


@dataclass(frozen=True)
class Point:
    day: str                    # YYYY-MM-DD, UTC
    count: int
    out_of: int | None = None   # everything that was watched that day, when the source says so


@dataclass(frozen=True)
class Signal:
    source: str                 # wikipedia-en, wikipedia-hr, news, hackernews
    subject: str                # the article, or the words that were searched
    counted: str                # what one unit is
    counted_by: str
    unit: str
    state: str = UNAVAILABLE
    reason: str = ""            # why it is too_little or unavailable
    change: float | None = None  # 0.5 = half more than before by the rule; None = not computed
    recent_total: int | None = None
    recent_from: str = ""
    recent_to: str = ""
    before_total: int | None = None
    before_from: str = ""
    before_to: str = ""
    fetched_on: str = ""        # the day the numbers were really fetched, also when they come from the cache
    from_cache: bool = False
    series: tuple[Point, ...] = ()

    def to_dict(self) -> dict:
        return asdict(self)


def change(points: Sequence[Point], newest: dt.date) -> dict:
    """The fields of a Signal that follow from its numbers. The recent week ends on the newest day that has a number; when that
    is more than five days before `newest`, the numbers are too old to speak of now. A day on which nothing was watched, or whose
    total is missing while other days have one, is a day without a number: its count says nothing."""
    whole = any(p.out_of is not None for p in points)
    points = [p for p in points if p.out_of or not whole]
    if not points:
        return {"state": TOO_LITTLE, "reason": "no day has a number"}
    by_day = {dt.date.fromisoformat(p.day): p for p in points}
    last = max(by_day)
    if (newest - last).days > 5:
        return {"state": TOO_LITTLE, "reason": f"the newest number is from {last}"}
    middle = last - dt.timedelta(RECENT_DAYS)
    first = middle - dt.timedelta(BEFORE_DAYS)
    recent = [p for d, p in by_day.items() if middle < d]
    before = [p for d, p in by_day.items() if first < d <= middle]
    now, then = sum(p.count for p in recent), sum(p.count for p in before)
    out = {"recent_total": now, "recent_from": str(middle + dt.timedelta(1)), "recent_to": str(last), "before_total": then,
           "before_from": str(first + dt.timedelta(1)), "before_to": str(middle)}
    if len(recent) < MIN_RECENT_DAYS or len(before) < MIN_BEFORE_DAYS:
        return {**out, "state": TOO_LITTLE, "reason": f"numbers for only {len(recent)} of {RECENT_DAYS} and {len(before)} of {BEFORE_DAYS} days"}
    # With a total per day the share counts, else the count per day: then a day more or less of watching is no trend.
    size, size_before = (sum(p.out_of if whole else 1 for p in part) for part in (recent, before))
    expected = then * size / size_before                       # what the recent days would count if nothing had changed
    if now + then < MIN_TOTAL:
        return {**out, "state": TOO_LITTLE, "reason": f"{now + then} counted in both periods together; the rule wants at least {MIN_TOTAL}"}
    out["change"] = round(now / expected - 1, 3) if expected else None
    up, down = now >= UP * expected, now <= DOWN * expected
    if (up or down) and abs(now - expected) <= 2 * math.sqrt(now + expected):
        return {**out, "state": TOO_LITTLE, "reason": "the difference is so small in numbers that chance could explain it"}
    usual, usual_before = (median(p.count / (p.out_of if whole else 1) for p in part) for part in (recent, before))
    if (up and usual <= UP * usual_before) or (down and usual >= DOWN * usual_before):
        return {**out, "state": STEADY, "reason": "a few unusual days make the difference; the median day moved less than the rule wants"}
    return {**out, "state": RISING if up else FALLING if down else STEADY, "reason": "" if expected else "nothing was counted before"}
