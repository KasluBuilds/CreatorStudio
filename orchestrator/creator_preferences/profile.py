"""The creator's profile: every preference with its origin, confidence and evidence, what contradicts it, and the creator's answers to it."""
from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass
from typing import Any, Iterator, Mapping, Sequence

from .aspects import ASPECTS, Aspect
from .learn import REVIEW_DAYS, Preference, instructed, learned, told, turned_down, when
from .store import EVERYWHERE, PreferenceError, Store, alive


@dataclass(frozen=True)
class Conflict:
    sides: tuple[dict, dict]        # {says, evidence: ids, last: date}
    question: str


@dataclass(frozen=True)
class Item:
    aspect: str
    scope: str                      # "general" or the project
    origin: str                     # stated | learned
    state: str                      # as in learn.Preference
    value: Any
    used: bool                      # False also for a learned rule that a general instruction covers
    confidence: float
    confidence_why: str
    evidence: tuple[str, ...]
    against: tuple[str, ...]
    first: str | None               # dates of the evidence; None when unknown
    last: str | None
    why: str
    conflict: Conflict | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now(now: datetime.datetime | None) -> datetime.datetime:
    return now or datetime.datetime.now(datetime.timezone.utc)


def _dates(ids: Sequence[str], entries: Sequence[Mapping]) -> tuple[str | None, str | None]:
    known = sorted(d for e in entries if e["id"] in ids and (d := when(e)))
    return (known[0].date().isoformat(), known[-1].date().isoformat()) if known else (None, None)


def says(a: Aspect, value: Any) -> str:
    return "nothing" if value is None else ("on" if value else "off") if a.switch else f"{value:g}"


def _conflict(a: Aspect, p: Preference, scope: str, entries: Sequence[Mapping]) -> Conflict | None:
    kinds = {e["id"]: e["kind"] for e in entries}
    words = [x for x in p.against if kinds[x] != "remark" and kinds[x] != "accepted"]
    if not p.against or (p.state not in ("instructed", "mixed") and not (p.usable and words)):
        return None
    side = {"evidence": list(p.against), "last": _dates(p.against, entries)[1]}
    if p.state == "mixed":
        return Conflict(({"says": "one group of remarks", "evidence": list(p.because), "last": _dates(p.because, entries)[1]}, {"says": "the others", **side}),
                        f"The feedback on {a.key} disagrees. Does one of them hold in general (`always`), or does it depend on the project (`always --project`)?")
    if p.state != "instructed":
        return Conflict(({"says": f"the feedback now adds up to {says(a, p.value)}", "evidence": list(p.because), "last": _dates(p.because, entries)[1]},
                         {"says": "an earlier confirmation of another value", **side, "evidence": words, "last": _dates(words, entries)[1]}),
                        f"Another value of {a.key} was confirmed before. Does {says(a, p.value)} hold now (`confirm`), or not (`reject`)?")
    first = {"says": f"instruction: {says(a, p.value)}", "evidence": list(p.because), "last": _dates(p.because, entries)[1]}
    where = "in general" if scope == EVERYWHERE else f"for {scope}"
    remarks = len(p.against) - len(words)
    other = " and ".join([f"{len(words)} statement(s) for another value"] * bool(words) + [f"later remarks on {remarks} project(s) that ask for something else"] * bool(remarks))
    if words:
        return Conflict((first, {"says": other, **side}), f"{a.key} = {says(a, p.value)} was said {where}, and something else was said or confirmed too. Which one holds? "
                        "Whoever said the other one can say this one (`always`); or take one back (`withdraw`).")
    return Conflict((first, {"says": other, **side}),
                    f"You said {a.key} = {says(a, p.value)} {where}, and later asked for something else. Does the instruction still hold? "
                    "Say it again, give a new one (`always`), or take it back (`withdraw`).")


def profile(entries: Sequence[Mapping], *, now: datetime.datetime | None = None, aspects: Sequence[str] | None = None) -> list[Item]:
    """`entries`: `Store.valid()`. Every preference there is, used or not: general ones first, then those of single projects."""
    out, now = [], _now(now)
    for key in ASPECTS if aspects is None else aspects:
        a = ASPECTS[key]
        projects = sorted({e["project"] for e in entries if e["kind"] in ("instruction", "limit") and e["aspect"] == key} - {EVERYWHERE})
        general = instructed(a, entries, EVERYWHERE)
        found = [(EVERYWHERE, "stated", general), (EVERYWHERE, "learned", learned(a, entries, now)), *((p, "stated", instructed(a, entries, p)) for p in projects)]
        for scope, origin, p in found:
            if p:
                covered = origin == "learned" and general is not None
                out.append(Item(key, "general" if scope == EVERYWHERE else scope, origin, p.state, p.value, p.usable and not covered, p.confidence, p.confidence_why, p.because, p.against,
                                *_dates(p.because, entries), p.why + ("; the general instruction comes first" if covered else ""), _conflict(a, p, scope, entries)))
    return out


# --------------------------------------------------------------------------------------------------- the creator's answers
def _rule(store: Store, aspect: str) -> tuple[Aspect, list[dict], Preference | None]:
    if aspect not in ASPECTS:
        raise PreferenceError(f"unknown aspect {aspect!r}")
    entries = store.valid()
    p = learned(ASPECTS[aspect], entries, store.clock())
    return ASPECTS[aspect], entries, p if p and p.usable else None


def _so_far(a: Aspect, entries: Sequence[Mapping]) -> list[str]:
    """All feedback on videos so far, and what was confirmed, whatever it says: "no" to a rule is no "yes" to its opposite,
    so neither the feedback behind the rule nor what it replaced or outvoted may make a rule afterwards."""
    down = turned_down(a, entries)
    return [e["id"] for e in entries if e["id"] not in down and (
        e["kind"] in ("remark", "confirm") and e["aspect"] == a.key or e["kind"] == "accepted" and a.key in e["used"])]


def confirm(store: Store, aspect: str, *, by: str, note: str = "") -> dict:
    """The creator agrees with a learned rule: its age starts again, and the number of projects no longer lowers its confidence."""
    a, _, p = _rule(store, aspect)
    if p is None:
        raise PreferenceError(f"there is no learned rule for {aspect} to confirm; to set one, say `always`")
    return store.add(kind="confirm", aspect=a.key, value=p.value, project=EVERYWHERE, seen=list(p.because), by=by, note=note)


def reject(store: Store, aspect: str, *, by: str, note: str = "") -> dict:
    """The creator does not want a learned rule. No feedback so far counts towards a general rule any more; only new feedback can."""
    a, entries, p = _rule(store, aspect)
    if p is None:
        raise PreferenceError(f"there is no learned rule for {aspect} to reject; an instruction is taken back with `withdraw`")
    return store.add(kind="reject", aspect=a.key, value=p.value, project=EVERYWHERE, seen=_so_far(a, entries), by=by, note=note)


def limit(store: Store, aspect: str, project: str, *, by: str, note: str = "") -> dict:
    """What holds in general holds only for this project from now on."""
    a, entries, p = _rule(store, aspect)
    general = told(a, entries, EVERYWHERE)
    if general is None and p is None:
        raise PreferenceError(f"no general preference for {aspect} is in use, so there is nothing to limit")
    value = general["value"] if general else p.value
    seen = [e["id"] for e in entries if e["kind"] == "instruction" and e["aspect"] == a.key and e["project"] == EVERYWHERE] + _so_far(a, entries)
    return store.add(kind="limit", aspect=a.key, value=value, project=project, seen=seen, by=by, note=note)


# --------------------------------------------------------------------------------------------------- what happened, and why
def history(entries: Sequence[Mapping], aspect: str | None = None) -> list[dict]:
    """`entries`: `Store.entries()`, with what was taken back. One row per preference that an entry changed, oldest first.
    That a rule became due for review only by the passing of time is not an entry and not listed; erased feedback is gone from here too."""
    if aspect is not None and aspect not in ASPECTS:
        raise PreferenceError(f"unknown aspect {aspect!r}")
    out, by_id = [], {e["id"]: e for e in entries}
    for n, e in enumerate(entries):
        source = by_id.get(e["entry"], {}) if e["kind"] == "withdraw" else e
        touched = [source["aspect"]] if "aspect" in source else [k for k in ASPECTS if k in source.get("used", {})]
        touched = [k for k in touched if aspect in (None, k)]
        if not touched or e["kind"] == "rejected":
            continue
        at = when(e)
        now = at or _now(None)
        before, after = ({(i.aspect, i.scope, i.origin): (i.state, i.value) for i in profile(alive(entries[:m]), now=now, aspects=touched)} for m in (n, n + 1))
        for key in sorted(before.keys() | after.keys()):
            if before.get(key) != after.get(key):
                out.append({"at": at.isoformat() if at else None, "entry": e["id"], "by": e["by"], "did": e["kind"], "aspect": key[0], "scope": key[1], "origin": key[2],
                            "before": before.get(key), "after": after.get(key)})
    return out


def _entry_line(a: Aspect, e: Mapping) -> str:
    at = when(e)
    what = {"remark": lambda: f"says {e['says']} (the video had {says(a, e['used'])})", "accepted": lambda: f"accepted the video (it had {says(a, e['used'].get(a.key))})"}.get(
        e["kind"], lambda: f"{e['kind']}: {says(a, e['value'])}")()
    where = "every project" if e["project"] == EVERYWHERE else e["project"]
    return f"{e['id']}, {at.date().isoformat() if at else 'date unknown'}, {where}, {e['by']}: {what}" + (f"; note: {_flat(e['note'])}" if e.get("note") else "")


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def _shown(a: Aspect, item: Item) -> str:
    value = says(a, item.value) if item.value is not None else "no value"
    return f"{value} ({item.origin}, {item.state}{'' if item.used else ', not used'}, confidence {item.confidence:.2f})"


def _item_lines(a: Aspect, i: Item, entries: Sequence[Mapping]) -> Iterator[str]:
    by_id = {e["id"]: e for e in entries}
    yield f"- **{i.scope}**: {_shown(a, i)}. {i.why}."
    yield f"  - confidence: {i.confidence_why}"
    yield f"  - evidence from {i.first or 'unknown'} to {i.last or 'unknown'}:"
    for title, ids in (("for", i.evidence), ("against", i.against)):
        yield from (f"    - {title}: {_entry_line(a, by_id[x])}" for x in ids)
    if i.conflict:
        yield f"  - conflict: {i.conflict.sides[0]['says']} (last {i.conflict.sides[0]['last'] or 'unknown'}) against {i.conflict.sides[1]['says']} (last {i.conflict.sides[1]['last'] or 'unknown'})"
        yield f"  - question: {i.conflict.question}"
    if i.state == "review_due":
        yield f"  - question: Does this still hold? `confirm {a.key}`, `reject {a.key}`, or `limit {a.key} --project ...`."


def explain(entries: Sequence[Mapping], aspect: str, *, now: datetime.datetime | None = None) -> str:
    """Everything about one aspect, for a person. `entries`: `Store.entries()`."""
    if aspect not in ASPECTS:
        raise PreferenceError(f"unknown aspect {aspect!r}")
    a, live = ASPECTS[aspect], alive(entries)
    items = profile(live, now=now, aspects=[aspect])
    default = f"The default is {says(a, a.default)} ({a.target} setting `{a.setting}`)."
    lines = [f"## {aspect}", "", f"{a.question} {default}", ""]
    lines += [x for i in items for x in _item_lines(a, i, live)] or ["No preference holds: nothing was said, or it was taken back or rejected."]
    rows = history(entries, aspect)
    if rows:
        def state(s):
            return "nothing" if s is None else s[0] + ("" if s[1] is None else f" {says(a, s[1])}")
        lines += ["", "What changed when:", "", *(f"- {(r['at'] or 'date unknown')[:10]} {r['scope']} ({r['origin']}): {state(r['before'])} -> {state(r['after'])}, by {r['did']} {r['entry']}" for r in rows)]
    return "\n".join(lines) + "\n"


def to_markdown(entries: Sequence[Mapping], *, now: datetime.datetime | None = None) -> str:
    """The whole profile for a person. `entries`: `Store.entries()`. It holds names and notes: keep it as private as the store."""
    now = _now(now)
    items = profile(alive(entries), now=now)
    out = ["# Creator profile", "", f"As of {now.date().isoformat()}. From what was said about finished videos; counting with fixed rules, no model. A learned rule without support for {REVIEW_DAYS} days is due for review."]
    ask = [f"- {i.aspect} ({i.scope}): {i.conflict.question if i.conflict else 'does this learned rule still hold?'}" for i in items if i.conflict or i.state == "review_due"]
    out += ["", "## Questions for the creator", "", *(ask or ["None."]), "", "## In use", ""]
    out += [f"- {i.aspect}, {i.scope}: {_shown(ASPECTS[i.aspect], i)}" for i in items if i.used] or ["Nothing."]
    for key in dict.fromkeys(i.aspect for i in items):
        out += ["", explain(entries, key, now=now).rstrip()]
    return "\n".join(out) + "\n"
