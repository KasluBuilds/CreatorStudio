"""The score: named parts, each with its own reason. A part that is not known is left out and lowers the confidence; it is never a 0."""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Mapping, Sequence

from trends import FALLING, RISING, STEADY, UNAVAILABLE, Signal, fit

from .same_story import Doc, folded_stems, publishers
from .state import RECENT_DAYS, number, report_days

# PROPOSED. The only place where the weights are written.
WEIGHTS = {"growth": 0.25, "recency": 0.15, "corroboration": 0.15, "engagement": 0.10, "interest_fit": 0.15, "persistence": 0.05,
           "source_reliability": 0.10, "language_region": 0.05}
MIN_KNOWN = 0.4                                           # with less known weight there is no score
MEDIUM, HIGH = 0.65, 0.85                                 # known weight for the confidence
RECENT, OLD = 1, 14                                       # days: full value up to the first, none from the second
CORROBORATION = {1: 0.2, 2: 0.5, 3: 0.7, 4: 0.85}         # none: 0, 5 and more: 1
RELIABILITY = {"primary": 1.0, "publisher": 0.7, "aggregator": 0.5, "community": 0.3}
FULL_AT = {"views": 100_000, "searches": 100_000, "people": 1_000}        # the count that gives the full value, on a logarithmic scale
LANGUAGE_OF = {"HR": "hr"}
RULE = (f"score = 100 * sum(weight * value) / sum(weight) over the parts that are known; no score when less than {MIN_KNOWN} of the weight is known. "
        "Weights and limits are PROPOSED. Growth only from daily counts, the last 7 days against the 28 before. The number of articles is the attention of editors, "
        "not of an audience. The order is a suggestion; a person chooses.")


def part(name: str, value: float | None, why: str, evidence: Sequence[str] = (), missing: str = "") -> dict:
    return {"name": name, "value": None if value is None else round(max(0.0, min(1.0, value)), 3), "weight": WEIGHTS[name], "why": why,
            "evidence": list(evidence), "missing": missing}


def _growth(signals: Sequence[Signal]) -> dict:
    known = [s for s in signals if s.state in (RISING, STEADY, FALLING)]
    said = [f"{s.source}, {s.subject}: {s.state}" + (f" {s.change:+.0%}" if s.change is not None else "") for s in signals if s.state != UNAVAILABLE]
    if not known:
        return part("growth", None, "", said, "; ".join(sorted({s.reason for s in signals if s.reason})) or "no daily counts over several weeks")
    values = [0.5 if s.state == STEADY else float(s.state == RISING) if s.change is None else 0.5 + s.change / 2 if s.change > 0 else 0.5 + s.change
              for s in known]                             # +100 % is 1, -50 % is 0
    clash = {RISING, FALLING} <= {s.state for s in known}
    return part("growth", sum(max(0.0, min(1.0, v)) for v in values) / len(values),
                f"the mean of {len(known)} signal(s) with a direction; steady is 0.5, twice as much is 1, half is 0" +
                ("; the signals CONTRADICT each other" if clash else ""), said)


def _kind(signal: Mapping) -> str:
    text = " ".join(str(signal.get(k) or "") for k in ("name", "unit", "counted")).lower()
    return next((kind for kind, words in (("searches", "search"), ("views", "view|pageview"), ("people", "point|comment|score|vote|answer|star"))
                 if re.search(rf"(?<![a-z])(?:{words})(?:s|es)?(?![a-z])", text)), "")


def _engagement(docs: Sequence[Doc]) -> dict:
    best, said, ids = None, [], []
    for d in docs:
        for s in d.item.get("signals") or []:
            value, kind = number(s.get("value")), _kind(s)
            if value is None or not kind:
                continue
            said.append((value, f"{'at least ' if s.get('at_least') else ''}{value:g} {s.get('unit') or kind}" + (f" on {s['day']}" if s.get("day") else "") +
                         (f", counted by {s['counted_by']}" if s.get("counted_by") else "")))
            ids.append(d.id)
            level = min(1.0, math.log10(1 + value) / math.log10(1 + FULL_AT[kind]))
            best = level if best is None else max(best, level)
    if best is None:
        return part("engagement", None, "", (), "nobody's reaction was counted (no searches, views, points or comments)")
    texts = [t for _, t in sorted(set(said), key=lambda x: (-x[0], x[1]))]
    return part("engagement", best, "the strongest count, on a logarithmic scale: " + "; ".join(texts[:3]), sorted(set(ids)))


def _fit(docs: Sequence[Doc], interests: Sequence[str]) -> dict:
    if not interests:
        return part("interest_fit", None, "", (), "no interests were given")
    texts = [t for d in docs for t in (d.item["title"], d.item.get("summary") or "") if t]
    words = {s for t in texts for s in folded_stems(t)}
    shares = [(len(own & words) / len(own), i) for i in interests if (own := folded_stems(i))]
    if not shares:
        return part("interest_fit", None, "", (), "the interests hold no word that can be compared")
    value = max(s for s, _ in shares)
    if not value:
        return part("interest_fit", 0, "shares no word with the interests; it may still fit in a way that words do not show")
    named = next(i for s, i in shares if s == value)
    shared = sorted({w for f in fit(texts, [named]) for w in f["shared_words"]}) or sorted(folded_stems(named) & words)
    own = folded_stems(named)
    return part("interest_fit", value, f"{len(own & words)} of {len(own)} word(s) of the interest \"{named}\": {', '.join(shared)}. Words only, not meaning",
                [d.id for d in docs if folded_stems(d.item["title"] + " " + (d.item.get("summary") or "")) & own])


def parts(docs: Sequence[Doc], copy_of: Mapping[str, str], signals: Sequence[Signal], now: dt.datetime, *, interests: Sequence[str] = (), region: str = "",
          reliability: Mapping[str, str] | None = None, blind: bool = False) -> list[dict]:
    """`blind`: so many sources failed in the last run that finding no article says nothing."""
    reports = [d for d in docs if d.id not in copy_of and d.item.get("kind") in ("article", "paper")]
    dated = [d for d in docs if d.at and d.at <= now + dt.timedelta(days=1) and d.item.get("kind") != "article_views"]
    out = [_growth(signals)]
    if dated:
        newest = max(dated, key=lambda d: (d.at, d.id))
        age = max(0.0, (now - newest.at).total_seconds() / 86400)
        out.append(part("recency", 1 - (age - RECENT) / (OLD - RECENT), f"the newest dated item is {age:.1f} day(s) old", [newest.id]))
    else:
        out.append(part("recency", None, "", (), "no item states when it was published"))
    who = publishers(reports)
    out.append(part("corroboration", CORROBORATION.get(len(who), 1.0),
                    f"{len(who)} publisher(s) that are not copies of each other: {', '.join(who[:8])}", [d.id for d in reports]) if who else
               part("corroboration", None, "", (), "no article about it was collected, but half of the sources or more could not be reached") if blind else
               part("corroboration", 0, "no article or paper about it is in this collection", [d.id for d in docs]))
    out += [_engagement(docs), _fit(docs, interests)]
    days = report_days(docs, copy_of, now)
    counted = sorted({p.day for s in signals for p in s.series if p.count})
    seen = sorted({str(d) for d in days} | set(counted))
    out.append(part("persistence", len(seen) / WEEKS_FULL, f"reported or counted on {len(seen)} different days, {seen[0]} to {seen[-1]}",
                    [d.id for d in dated]) if len(seen) > 1 else
               part("persistence", None, "", (), "seen on one day only; that says nothing about how long it lasts" if seen else "no day is known"))
    known = {d.id: RELIABILITY[r] for d in docs if d.id not in copy_of and (r := (reliability or {}).get(d.item.get("source") or "")) in RELIABILITY}
    best = ", ".join(sorted({f"{d.item['source']} ({reliability[d.item['source']]})" for d in docs if d.id in known}))
    out.append(part("source_reliability", max(known.values()), f"the best source: {best}" +
                    ". An estimate per kind of source, not a check of this story", sorted(known)) if known else
               part("source_reliability", None, "", (), "nothing is recorded about the kind of its sources"))
    if not region:
        out.append(part("language_region", None, "", (), "no region was asked for"))
    else:
        wanted = LANGUAGE_OF.get(region.upper(), "")
        here = [d for d in docs if (d.item.get("region") or "").upper() == region.upper() or (wanted and (d.item.get("language") or "")[:2] == wanted)]
        other = sorted({d.item.get("language") or d.item.get("region") for d in docs} - {"", None})
        out.append(part("language_region", 1, f"{len(here)} of {len(docs)} item(s) are for {region.upper()} or in its language",
                        [d.id for d in here]) if here else
                   part("language_region", 0.3, f"seen only elsewhere ({', '.join(other)}); that can also be a gap", [d.id for d in docs]) if other else
                   part("language_region", None, "", (), "no item states a language or region"))
    return out


WEEKS_FULL = 2 * RECENT_DAYS                              # different days that give the full value for persistence


def total(score_parts: Sequence[Mapping]) -> tuple[float | None, float]:
    """(score or None, known weight)."""
    known = [p for p in score_parts if p["value"] is not None]
    weight = sum(p["weight"] for p in known)
    return (round(100 * sum(p["weight"] * p["value"] for p in known) / weight, 1) if weight >= MIN_KNOWN - 1e-9 else None), round(weight, 3)


def confidence(score_parts: Sequence[Mapping], weight: float, signals: Sequence[Signal], publishers_n: int) -> tuple[str, str]:
    missing = [p["name"] for p in score_parts if p["value"] is None]
    clash = {RISING, FALLING} <= {s.state for s in signals}
    high = weight >= HIGH - 1e-9 and "growth" not in missing and publishers_n >= 2
    level = "low" if clash or weight < MEDIUM - 1e-9 else "high" if high else "medium"
    reason = f"{weight:.0%} of the weight is known" + (f"; missing: {', '.join(missing)}" if missing else "") + \
             ("; signals contradict each other" if clash else "") + ("; one publisher only" if publishers_n == 1 else "; no article or paper" if not publishers_n else "")
    return level, reason
