"""From feedback to preferences. Counting with stated rules, no model: the same feedback always gives the same answer."""
from __future__ import annotations

import datetime
import statistics
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .aspects import ASPECTS, Aspect
from .store import EVERYWHERE, PreferenceError

PROJECTS = 3                    # remarks from this many projects before something counts as general
AGREE = 0.75                    # part of the votes that must fit the value
ACCEPTED = 0.5                  # an accepted edit without a remark says less than a remark
REVIEW_DAYS = 365               # a learned rule nobody has supported for this long is due for review
ENOUGH = PROJECTS + 1           # projects from which their number no longer lowers the confidence
CEILING = 0.95                  # nothing is certain, not even a clear instruction


@dataclass(frozen=True)
class Preference:
    aspect: str
    state: str                  # instructed | learned | review_due (learned, but old) | mixed (feedback disagrees) | too_little | out_of_reach
    value: Any                  # None unless usable
    because: tuple[str, ...]    # ids of the feedback behind it
    against: tuple[str, ...]
    why: str
    confidence: float = 0.0     # see `learned`; how sure the preference is, whether or not it is used
    confidence_why: str = ""

    @property
    def usable(self) -> bool:
        return self.state in ("instructed", "learned", "review_due")


def when(e: Mapping) -> datetime.datetime | None:
    """When it was said; None when the line does not say (a line typed by hand)."""
    try:
        at = datetime.datetime.fromisoformat(e["at"])
        return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)
    except (KeyError, TypeError, ValueError):
        return None


def turned_down(a: Aspect, entries: Sequence[Mapping]) -> set[str]:
    """Feedback that no longer counts towards a general rule, because the creator rejected the rule or limited it to a project."""
    return {x for e in entries if e["kind"] in ("reject", "limit") and e["aspect"] == a.key for x in e["seen"]}


def told(a: Aspect, entries: Sequence[Mapping], scope: str) -> Mapping | None:
    """The newest instruction for this project, or for every project. A limit is an instruction for its project."""
    down = turned_down(a, entries) if scope == EVERYWHERE else ()
    return next((e for e in reversed(entries) if e["kind"] in ("instruction", "limit") and e["aspect"] == a.key and e["project"] == scope and e["id"] not in down), None)


def _wanted(a: Aspect, e: Mapping) -> Any:
    """The value a remark asks for: one step from what the judged video had."""
    if a.switch:
        return {"on": True, "off": False}.get(e.get("says"), e["used"])
    used, says = e["used"], e.get("says", "right")
    value = a.limit(used + {"less": -a.step, "more": a.step}.get(says, 0))
    # a video outside the limits: coming back inside is fine when it is the way that was asked for, never against it
    against = {"less": value > used, "more": value < used, "right": value != a.limit(used) or not a.low <= used <= a.high}[says]
    return used if against else value


def fits(a: Aspect, e: Mapping, value: Any) -> bool:
    if a.switch:
        return _wanted(a, e) == value
    says, used = e.get("says", "right"), e["used"]
    at_limit = _wanted(a, e) == used                       # asked for less at the lowest value there is
    return {"less": value < used or (at_limit and value == used), "more": value > used or (at_limit and value == used),
            "right": abs(value - used) <= a.step / 2 + 1e-9}[says]


def instructed(a: Aspect, entries: Sequence[Mapping], scope: str) -> Preference | None:
    e = told(a, entries, scope)
    if e is None:
        return None
    where = "for every project" if scope == EVERYWHERE else "for this project"
    remarks, words = _later_against(a, entries, e), other_words(a, entries, scope, e["value"])
    against = tuple(v["id"] for v in (*words, *remarks))
    sure = CEILING / (1 + len(against))
    reasons = [f"later remarks on {len(remarks)} project(s)"] * bool(remarks) + [f"{len(words)} statement(s) that still stand"] * bool(words)
    return Preference(a.key, "instructed", e["value"], (e["id"],), against, f"{e['by']} said so {where}", round(sure, 2),
                      f"said outright: {CEILING:g}" + (f", divided by {1 + len(against)} because {' and '.join(reasons)} say otherwise" if against else ""))


def other_words(a: Aspect, entries: Sequence[Mapping], scope: str, value: Any, kinds: Sequence[str] = ("instruction", "limit", "confirm")) -> list[Mapping]:
    """The last word of each person on this scope where it is another value. Somebody else's newer word does not settle it; the person's own does."""
    down = turned_down(a, entries) if scope == EVERYWHERE else ()
    last = {e["by"].casefold(): e for e in entries if e["kind"] in kinds and e["aspect"] == a.key and e["project"] == scope and e["id"] not in down}
    return [e for e in last.values() if e["value"] != value]


def _later_against(a: Aspect, entries: Sequence[Mapping], e: Mapping) -> list[Mapping]:
    """The newest remark of each project since the instruction, where it asks for something else. A project with its own instruction is left out,
    and so is what the creator set aside with a rejected or limited rule."""
    down = turned_down(a, entries) if e["project"] == EVERYWHERE else ()
    n = next(i for i, x in enumerate(entries) if x["id"] == e["id"])
    own = {x["project"] for x in entries if x["kind"] in ("instruction", "limit") and x["aspect"] == a.key} if e["project"] == EVERYWHERE else set()
    newest = {x["project"]: x for x in entries[n + 1:] if x["kind"] == "remark" and x["aspect"] == a.key and x["id"] not in down
              and (x["project"] not in own if e["project"] == EVERYWHERE else x["project"] == e["project"])}
    return [x for x in newest.values() if not fits(a, x, e["value"])]


def _age(dates: Sequence[datetime.datetime | None], now: datetime.datetime) -> tuple[float, int | None]:
    """(factor, days since the newest). Full until half the review period, then falling evenly to one half at its end. Unknown counts as one half."""
    known = [d for d in dates if d]
    if not known:
        return 0.5, None
    days = max(0, (now - max(known)).days)
    return min(1.0, max(0.5, 1.5 - days / REVIEW_DAYS)), days


def learned(a: Aspect, entries: Sequence[Mapping], now: datetime.datetime) -> Preference | None:
    """What remarks on videos add up to for every project.

    Confidence = agreement (share of the votes that fit) x projects (remarks that fit / ENOUGH, at most 1; 1 when the creator has confirmed the value and
    remarks from PROJECTS projects still fit it) x age (`_age` of the newest support), at most CEILING."""
    down = turned_down(a, entries)
    votes: dict[str, dict] = {}                            # one vote per project: its newest remark, else its newest acceptance
    for e in entries:
        if e["id"] in down:
            continue
        if e["kind"] == "remark" and e["aspect"] == a.key:
            votes[e["project"]] = dict(e)
        elif e["kind"] == "accepted" and a.key in e["used"] and votes.get(e["project"], {}).get("kind") != "remark":
            votes[e["project"]] = {**e, "used": e["used"][a.key]}
    remarks = [v for v in votes.values() if v["kind"] == "remark"]
    if not remarks:
        return None
    if a.switch:
        yes = sum(_wanted(a, v) for v in remarks)
        value: Any = yes * 2 > len(remarks)
    else:
        wanted = [_wanted(a, v) for v in remarks]
        middle = statistics.median(wanted)          # the wish that fits most remarks; of equals the one in the middle
        value = min(wanted, key=lambda w: (-sum(fits(a, v, w) for v in remarks), abs(w - middle)))
    weight = {k: 1.0 if v["kind"] == "remark" else ACCEPTED for k, v in votes.items()}
    good = [k for k, v in votes.items() if fits(a, v, value)]
    share = sum(weight[k] for k in good) / sum(weight.values())
    because, against = tuple(votes[k]["id"] for k in good), tuple(v["id"] for k, v in votes.items() if k not in good)
    against += tuple(e["id"] for e in other_words(a, entries, EVERYWHERE, value, ("confirm",)))
    count = f"{len(good)} of {len(votes)} projects fit"
    support = [v for v in remarks if fits(a, v, value)]
    # a confirmation agrees with a rule: without the remarks that make it one, it says nothing
    yes_to_it = [e for e in entries if len(support) >= PROJECTS and e["kind"] == "confirm" and e["aspect"] == a.key and e["value"] == value and e["id"] not in down]
    age, days = _age([when(e) for e in (*(votes[k] for k in good), *yes_to_it)], now)
    many = 1.0 if yes_to_it else min(1.0, len(support) / ENOUGH)
    sure = (round(min(CEILING, share * many * age), 2),
            f"agreement {share:.2f} x projects {many:.2f}" + (" (confirmed)" if yes_to_it else f" ({len(support)} of {ENOUGH})") + f" x age {age:.2f} (" + ("date unknown" if days is None else f"{days} days") + ")")
    if share < AGREE:
        return Preference(a.key, "mixed", None, because, against, f"the feedback disagrees ({count}); say what holds in general, or per project", *sure)
    if len(support) < PROJECTS:
        return Preference(a.key, "too_little", None, because, against, f"remarks on {len(remarks)} project(s); a general rule needs {PROJECTS}", *sure)
    if not a.switch and not a.low <= value <= a.high:
        return Preference(a.key, "out_of_reach", None, because, against, f"the wish lies outside what may be set ({a.low:g} to {a.high:g}); set it for the project by hand", *sure)
    because += tuple(e["id"] for e in yes_to_it)
    if days is not None and days > REVIEW_DAYS:
        return Preference(a.key, "review_due", value, because, against, f"{count}, but nothing has supported it for {days} days: confirm or reject it", *sure)
    return Preference(a.key, "learned", value, because, against, count, *sure)


def preferences(entries: Sequence[Mapping], project: str | None = None, *, now: datetime.datetime | None = None) -> list[Preference]:
    """`entries`: `Store.valid()`. With `project`, its own instructions come before the general ones."""
    project, now = project.strip().casefold() if project else None, now or datetime.datetime.now(datetime.timezone.utc)
    scopes = ((project,) if project and project != EVERYWHERE else ()) + (EVERYWHERE,)
    return [p for a in ASPECTS.values() if (p := next((x for s in scopes if (x := instructed(a, entries, s))), None) or learned(a, entries, now))]


@dataclass(frozen=True)
class Change:
    aspect: str
    target: str
    setting: str
    before: Any
    after: Any
    why: str
    because: tuple[str, ...]


def apply(found: Sequence[Preference], settings: Mapping[str, Mapping[str, Any]], fixed: Sequence[str] = ()) -> tuple[dict, list[Change], list[str]]:
    """(settings with the preferences in them, what changed and why, what was left alone and why).

    `settings`: {"editor": {...}, "shorts": {...}} as they would be without preferences. `fixed`: "editor.captions" and the like, set by
    the creator for this very project: they are never changed."""
    out = {k: dict(v) for k, v in settings.items()}
    changes, left = [], []
    for p in found:
        a = ASPECTS.get(p.aspect)
        if a is None:
            raise PreferenceError(f"unknown aspect {p.aspect!r}")
        name = f"{a.target}.{a.setting}"
        if not p.usable:
            left.append(f"{a.key}: {p.why}")
        elif name in fixed:
            left.append(f"{a.key}: {name} is set for this project")
        elif a.target in out:
            before = out[a.target].get(a.setting, a.default)
            if before != p.value:
                out[a.target][a.setting] = p.value
                changes.append(Change(a.key, a.target, a.setting, before, p.value, p.why, p.because))
        else:
            left.append(f"{a.key}: no {a.target} settings were given")
    return out, changes, left
