"""From feedback to preferences. Counting with stated rules, no model: the same feedback always gives the same answer."""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .aspects import ASPECTS, Aspect
from .store import EVERYWHERE, PreferenceError

PROJECTS = 3                    # remarks from this many projects before something counts as general
AGREE = 0.75                    # part of the votes that must fit the value
ACCEPTED = 0.5                  # an accepted edit without a remark says less than a remark


@dataclass(frozen=True)
class Preference:
    aspect: str
    state: str                  # instructed | learned | mixed (feedback disagrees) | too_little | out_of_reach
    value: Any                  # None unless instructed or learned
    because: tuple[str, ...]    # ids of the feedback behind it
    against: tuple[str, ...]
    why: str

    @property
    def usable(self) -> bool:
        return self.state in ("instructed", "learned")


def _wanted(a: Aspect, e: Mapping) -> Any:
    """The value a remark asks for: one step from what the judged video had."""
    if a.switch:
        return {"on": True, "off": False}.get(e.get("says"), e["used"])
    used, says = e["used"], e.get("says", "right")
    value = a.limit(used + {"less": -a.step, "more": a.step}.get(says, 0))
    # a video outside the limits: coming back inside is fine when it is the way that was asked for, never against it
    against = {"less": value > used, "more": value < used, "right": value != a.limit(used) or not a.low <= used <= a.high}[says]
    return used if against else value


def _fits(a: Aspect, e: Mapping, value: Any) -> bool:
    if a.switch:
        return _wanted(a, e) == value
    says, used = e.get("says", "right"), e["used"]
    at_limit = _wanted(a, e) == used                       # asked for less at the lowest value there is
    return {"less": value < used or (at_limit and value == used), "more": value > used or (at_limit and value == used),
            "right": abs(value - used) <= a.step / 2 + 1e-9}[says]


def _one(a: Aspect, entries: Sequence[Mapping], project: str | None) -> Preference | None:
    for scope in ((project,) if project and project != EVERYWHERE else ()) + (EVERYWHERE,):
        told = [e for e in entries if e["kind"] == "instruction" and e["aspect"] == a.key and e["project"] == scope]
        if told:
            where = "for every project" if scope == EVERYWHERE else "for this project"
            return Preference(a.key, "instructed", told[-1]["value"], (told[-1]["id"],), (), f"{told[-1]['by']} said so {where}")
    votes: dict[str, dict] = {}                            # one vote per project: its newest remark, else its newest acceptance
    for e in entries:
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
        value = min(wanted, key=lambda w: (-sum(_fits(a, v, w) for v in remarks), abs(w - middle)))
    weight = {k: 1.0 if v["kind"] == "remark" else ACCEPTED for k, v in votes.items()}
    good = [k for k, v in votes.items() if _fits(a, v, value)]
    share = sum(weight[k] for k in good) / sum(weight.values())
    because, against = tuple(votes[k]["id"] for k in good), tuple(v["id"] for k, v in votes.items() if k not in good)
    count = f"{len(good)} of {len(votes)} projects fit"
    if share < AGREE:
        return Preference(a.key, "mixed", None, because, against, f"the feedback disagrees ({count}); say what holds in general, or per project")
    if len([v for v in remarks if _fits(a, v, value)]) < PROJECTS:
        return Preference(a.key, "too_little", None, because, against, f"remarks on {len(remarks)} project(s); a general rule needs {PROJECTS}")
    if not a.switch and not a.low <= value <= a.high:
        return Preference(a.key, "out_of_reach", None, because, against, f"the wish lies outside what may be set ({a.low:g} to {a.high:g}); set it for the project by hand")
    return Preference(a.key, "learned", value, because, against, count)


def preferences(entries: Sequence[Mapping], project: str | None = None) -> list[Preference]:
    """`entries`: `Store.valid()`. With `project`, its own instructions come before the general ones."""
    project = project.strip().casefold() if project else None
    return [p for a in ASPECTS.values() if (p := _one(a, entries, project))]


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
