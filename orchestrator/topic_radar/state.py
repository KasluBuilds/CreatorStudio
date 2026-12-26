"""What can be said about the course of a topic, and why. A direction comes only from daily counts by the rule of `trends`; how many articles
there are is the attention of editors and never becomes one."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import fields, replace
from statistics import median
from typing import Iterable, Mapping, Sequence

from trends import FALLING, RISING, STEADY, TOO_LITTLE, UNAVAILABLE, Point, Signal, change
from trends.signals import BEFORE_DAYS, RECENT_DAYS

from .same_story import Doc, publishers, when

EMERGING, ESTABLISHED, SPIKE, EVERGREEN, BREAKING, WEAK, NO_HISTORY = (
    "emerging", "established", "temporary_spike", "evergreen", "breaking", "weak_signal", "not_enough_history")
WANTED_DAYS = RECENT_DAYS + BEFORE_DAYS
BREAKING_HOURS, BREAKING_PUBLISHERS = 24, 3               # PROPOSED
LONG_DAYS = 14                                            # PROPOSED: coverage over so many days is more than one news event
PEAK = 3.0                                                # PROPOSED: a day with so many times the median day is a peak
PEAK_DAYS = 14                                            # PROPOSED: a peak longer ago is history and no current spike
NEAR = 1.5                                                # PROPOSED: at most so many times the usual day is "back near the usual day"
STILL_FALLING = 0.8                                       # PROPOSED: when the median of three days is below this part of the three before, it still falls
AGAIN = 3                                                 # PROPOSED: so many peaks of similar height with quiet days between them are a habit and no spike
_FIELDS = {f.name for f in fields(Signal)}


def as_signal(s: Signal | Mapping) -> Signal:
    """A Signal as given or as `Signal.to_dict()` wrote it. ValueError for anything else."""
    if isinstance(s, Signal):
        return s
    if not isinstance(s, Mapping) or not {"source", "subject", "counted", "counted_by", "unit"} <= set(s) or \
            s.get("state") not in (RISING, STEADY, FALLING, TOO_LITTLE, UNAVAILABLE):
        raise ValueError("a trends signal needs source, subject, counted, counted_by, unit and a known state")
    d = {k: v for k, v in s.items() if k in _FIELDS}
    d["series"] = tuple(p if isinstance(p, Point) else Point(**p) for p in d.get("series") or ())
    return Signal(**d)


def number(x: object) -> float | None:
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < 1e15 else None


def from_observations(docs: Sequence[Doc], observations: Mapping[str, Sequence[Mapping]], today: dt.date) -> list[Signal]:
    """One Signal per thing that a source counts per day and that was stored. A number without its day (points of a discussion, "at least 200
    searches") is a level and gives no direction. Of several numbers for one day the newest observation counts."""
    days: dict[tuple, dict[str, tuple[str, int]]] = defaultdict(dict)
    for d in docs:
        for o in [{"at": d.item.get("collected_at") or "", "signals": d.item.get("signals") or []}, *(observations.get(d.id) or [])]:
            for s in o.get("signals") or []:
                value, day, at = number(s.get("value")), s.get("day"), str(o.get("at") or "")
                if value is None or value != int(value) or s.get("at_least") or not day or len(str(day)) != 10 or when(day) is None or when(day).date() > today:
                    continue
                key = (d.item.get("source") or "", d.item["title"], str(s.get("counted") or s.get("name") or ""), str(s.get("counted_by") or ""),
                       str(s.get("unit") or ""))
                if day not in days[key] or at >= days[key][day][0]:
                    days[key][day] = (at, int(value))
    out = []
    for (source, subject, counted, by, unit), seen in sorted(days.items()):
        points = tuple(Point(day, n) for day, (_, n) in sorted(seen.items()))
        found = change(points, today)
        have = sum((today - dt.date.fromisoformat(p.day)).days < WANTED_DAYS + 5 for p in points)
        if found["state"] == TOO_LITTLE and have < WANTED_DAYS:
            found["reason"] = (f"numbers for {have} day(s); the rule compares {RECENT_DAYS} days with the {BEFORE_DAYS} before, "
                               f"so {WANTED_DAYS - have} more are needed")
        out.append(Signal(source, subject, counted, by, unit, fetched_on=max(at for at, _ in seen.values())[:10], series=points, **found))
    return out


def _course(s: Signal, today: dt.date) -> tuple[str, str]:
    """What the days themselves show and an average of a week hides: ("spike" | "fading" | "jump" | "", in words)."""
    if s.state not in (RISING, STEADY, FALLING) or len(s.series) < WANTED_DAYS - 5:
        return "", ""
    whole = any(p.out_of is not None for p in s.series)
    points = sorted((p for p in s.series if p.out_of or not whole), key=lambda p: p.day)[-WANTED_DAYS:]
    if len(points) <= RECENT_DAYS:
        return "", ""
    rate = [p.count / (p.out_of if whole else 1) for p in points]
    usual = median(rate[:-RECENT_DAYS]) or median(rate)
    piece = 1 / median(p.out_of for p in points) if whole else 1          # what a single article or view makes; nothing is a peak against zero
    level = max(usual, piece)
    limit = PEAK * level
    high = [k for k, r in enumerate(rate) if r >= limit]
    new = [k for k in high if (today - dt.date.fromisoformat(points[k].day)).days <= PEAK_DAYS]
    top = max(new or range(len(rate)), key=lambda k: (rate[k], k))            # of the latest wave: an earlier and higher one is history
    last, before = rate[-3:], rate[-6:-3]
    where, said = f"{s.source} ({s.subject})", f"{points[top].count} on {points[top].day}"
    now = f"{', '.join(str(p.count) for p in points[-3:])} on the last three days" + ("" if whole else f", {usual:g} on a usual day")
    if not any(rate[-RECENT_DAYS:]):
        most = max(points, key=lambda p: p.count / (p.out_of if whole else 1))
        return "fading", f"{where}: nothing was counted in the last {RECENT_DAYS} days; the highest day was {most.count} on {most.day}"
    if high:
        since = rate[top:]
        falling = len(since) >= 4 and (median(last) < STILL_FALLING * median(before) or all(x > y for x, y in zip(since, since[1:])))
        tall = [k for k in high if rate[k] >= rate[top] / 2]
        again = sum(j - i > 3 for i, j in zip(tall, tall[1:])) >= AGAIN - 1  # it comes back, like a weekly programme
        if median(last) <= NEAR * level and max(last) < 2 * level:
            habit = again and s.state != RISING                 # peaks that repeat are no spike, but back at the usual day nothing rises either
            return ("", "") if not new or habit else ("spike", f"{where}: {said}, and now back near the usual day ({now})")
        if falling:
            return "fading", f"{where}: {said}, falling since, and not back at the usual day yet ({now}); how it settles is not known"
        if s.state == STEADY and max(last) >= limit and not again:
            return "jump", f"{where}: a jump in the last days ({now}); too short to call it a trend, and not steady either"
    elif s.state == STEADY and min(rate[-2:]) >= 2 * max(usual, 5 * piece):
        return "jump", f"{where}: the last two days are at twice the usual day or more ({now}); too short to call it a trend, and not steady either"
    return "", ""


def judge(signals: Sequence[Signal], today: dt.date) -> tuple[list[Signal], list[str], list[str]]:
    """(the signals as they count here, spikes that are over, other courses without a direction). After a spike the level is the usual one again,
    whatever the weekly average says; a jump or a fall that is still under way has no direction."""
    out, spikes, unsettled = [], [], []
    for s in signals:
        kind, words = _course(s, today)
        if kind == "spike":
            spikes.append(words)
            s = replace(s, state=STEADY, change=None, reason=words)
        elif kind:
            unsettled.append(words)
            s = replace(s, state=TOO_LITTLE, change=None, reason=words)
        out.append(s)
    return out, spikes, unsettled


def report_days(docs: Iterable[Doc], copy_of: Mapping[str, str]) -> list[dt.date]:
    return sorted({d.at.date() for d in docs if d.at and d.id not in copy_of and
                   d.item.get("kind") in ("article", "paper", "discussion")})


def state_of(docs: Sequence[Doc], copy_of: Mapping[str, str], signals: Sequence[Signal], now: dt.datetime) -> tuple[str, str, int]:
    """`docs` without dates in the future. Returns (state, reason, days with numbers that are missing before a direction can be computed)."""
    signals, spikes, unsettled = judge(signals, now.date())
    up, down, level = ([s for s in signals if s.state == x] for x in (RISING, FALLING, STEADY))
    names = lambda group: ", ".join(f"{s.source} ({s.subject}{f', {s.change:+.0%}' if s.change is not None else ''})" for s in group)  # noqa: E731
    days = report_days(docs, copy_of)
    span = (days[-1] - days[0]).days if days else 0
    reports = [d for d in docs if d.id not in copy_of and d.item.get("kind") in ("article", "paper")]
    who = publishers(reports)
    covered = f"reports on {len(days)} day(s) from {days[0]} to {days[-1]}" if days else "no report has a publication date"
    if up and down:
        return WEAK, f"the signals contradict each other: rising in {names(up)}; falling in {names(down)}", 0
    if up:
        return EMERGING, f"rising in {names(up)}, the last {RECENT_DAYS} days against the {BEFORE_DAYS} before" + \
            (f"; steady in {names(level)}" if level else "") + "".join(f"; {x}" for x in unsettled), 0
    if spikes:
        return SPIKE, "; ".join(spikes + unsettled) + (f"; falling in {names(down)}" if down else ""), 0
    if down and not unsettled:
        return ESTABLISHED, f"it was counted over {WANTED_DAYS} days and is falling in {names(down)}" + (f"; steady in {names(level)}" if level else ""), 0
    if level and not unsettled:
        fresh = days and (now.date() - days[-1]).days <= RECENT_DAYS and span < LONG_DAYS
        if fresh:
            return ESTABLISHED, f"steady in {names(level)}, and there are new reports ({covered})", 0
        return EVERGREEN, f"steady in {names(level)} without depending on a news event of these days ({covered})", 0
    have = max((sum((now.date() - dt.date.fromisoformat(p.day)).days < WANTED_DAYS + 5 for p in s.series) for s in signals), default=0)
    missing = max(WANTED_DAYS - have, 0)
    need = (f"no direction: {have} day(s) with numbers of the {WANTED_DAYS} that are compared, {missing} missing" + "".join(f"; {x}" for x in unsettled) if missing else
            "no direction: " + "; ".join(sorted({s.reason for s in signals if s.state == TOO_LITTLE and s.reason})))
    timed = sorted(d.at for d in reports if d.at and len(str(d.item.get("published"))) > 10 and d.at <= now)
    all_dated = all(d.at for d in reports)
    if len(who) >= BREAKING_PUBLISHERS and timed and all_dated and now - min(d.at for d in reports) <= dt.timedelta(hours=BREAKING_HOURS):
        return BREAKING, f"{len(who)} publishers within {BREAKING_HOURS} hours, the first at {timed[0].isoformat()}. " \
                         f"That is the attention of editors, not of an audience; {need}", missing
    if span >= LONG_DAYS and len(days) >= 4 and len(who) >= 2:
        return ESTABLISHED, f"{covered}, by {len(who)} publishers. That is the attention of editors; {need}", missing
    if days and (now.date() - days[-1]).days > LONG_DAYS:
        return WEAK, f"the newest report is from {days[-1]}; {need}", missing
    if len(who) >= 2 or unsettled or any(p.count for s in signals for p in s.series):
        return NO_HISTORY, need + (f"; {covered}" if days else ""), missing
    return WEAK, f"{'one publisher' if who else 'no publisher reports it'} and nothing counted over days; {need}", missing
