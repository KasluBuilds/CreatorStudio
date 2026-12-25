"""The package itself, joined from the choice and the research report. Every line that states something has a type.

quotation: words of a stored page. paraphrase: written by a named person. analysis: what the program or the radar counted,
with the rule. suggestion: an idea by a simple rule, tied to the quotes or questions it comes from.
"""
from __future__ import annotations

import datetime as dt
from typing import Mapping, Sequence

from source_reading.kinds import ACADEMIC, COMMENTARY, PRIMARY, REFERENCE, SOCIAL, UNKNOWN
from source_reading.statements import _meet, amounts
from source_reading.web import site

from . import suggest
from .choice import day

SCHEMA = "research_package.package/1"
NOTE = ("Nobody has checked whether the quotes are true or answer the question; they were found by matching words. A suggestion is an idea, not a fact. "
        "Nothing here is a line to speak.")
OLD_AFTER_YEARS = 5
RENEW_AFTER_DAYS = {"breaking": 1, "temporary_spike": 3, "emerging": 7, "weak_signal": 14, "not_enough_history": 14, "established": 60, "evergreen": 180}
OLD_NEWS_DAYS = 30                      # for a topic whose state is breaking, temporary_spike or emerging


def analysis(text: str, by: str = "program", **more) -> dict:
    return {"type": "analysis", "by": by, "text": text, **more}


def package(choice: Mapping, report: Mapping, reading: Mapping, language: str, now: dt.datetime) -> dict:
    """`report`: source_reading.build_report. Only quotes that it found again on the stored pages come in."""
    topic, questions, today = choice["topic"], choice["questions"], now.date()
    sources = [_source(s, i) for i, s in enumerate(report["sources"], 1)]
    claims, conflicts = _claims(report, reading, sources), []
    by_id = {c["id"]: c for c in claims}
    for d in report["conflicts"]:
        pair = [by_id[d["first"]], by_id[d["second"]]]
        conflicts.append(analysis(f"The sources differ about: {d['what']}. {d['note']}", claims=[c["id"] for c in pair],
                                  sides=[{"claim": c["id"], "quote": c["text"], "source": c["source"], "published": c["published"]} for c in pair]))
    copies = [set(x["sites"]) for x in report["same_words"]]
    for c in claims:
        c["confidence"] = _confidence(c, claims, copies)
    quoted = {c["source"] for c in claims}
    primary = [s["id"] for s in sources if s["kind"] == PRIMARY and s["id"] in quoted]
    return {
        "schema": SCHEMA, "note": NOTE, "made_at": now.isoformat(timespec="seconds"), "language": language, "status": "has_quotes" if claims else "no_quotes",
        "topic": {"id": str(topic.get("id") or ""), "title": topic["title"], "category": str(topic.get("category") or ""), "state": str(topic.get("state") or "")},
        "choice": {k: choice[k] for k in ("chosen_by", "chosen_at", "angle", "audience", "central_idea")},
        "questions": [{"id": f"q{i + 1}", "text": q, "asked_by": choice["chosen_by"]} for i, q in enumerate(questions)],
        "why_now": _why_now(topic, today), "claims": claims, "sources": sources,
        "source_groups": {"primary": primary, "supporting": [s["id"] for s in sources if s["id"] in quoted and s["id"] not in primary],
                          "note": "primary: only what the address rules or the index call an official or government source. A scholarly work stays 'academic', "
                                  "because whether it is the original study was not established."},
        "conflicts": conflicts, "context": _context(topic, claims, sources, today), "unknowns": _unknowns(topic, report, claims, sources, questions, today),
        "directions": suggest.directions(questions, claims, conflicts, language), "visuals": suggest.visuals(questions, claims, conflicts, language),
        "risks": suggest.risks(questions, claims, choice["angle"], language), "freshness": _freshness(topic, sources, quoted, today)}


def _source(s: Mapping, n: int) -> dict:
    return {"id": f"src{n}", "title": s["title"], "url": s["final_url"], "site": site(s["final_url"]), "publisher": s.get("publisher") or "", "authors": list(s.get("authors") or ()),
            "published": s["published"], "modified": s.get("modified"), "retrieved_on": s["retrieved_on"], "language": s.get("language") or "",
            "kind": s.get("kind") or UNKNOWN, "kind_reason": s.get("kind_reason") or "", "stated_by": dict(s.get("came_from") or {}), "notes": list(s.get("notes") or ()),
            "file": s["file"], "text_sha256": s["text_sha256"]}


def _claims(report: Mapping, reading: Mapping, sources: Sequence[Mapping]) -> list[dict]:
    raw, by_url = {s["id"]: s for s in reading["statements"]}, {s["url"]: s for s in sources}
    out: dict[str, dict] = {}
    for n, q in enumerate(report["questions"], 1):
        for x in q["quotes"]:
            if x["id"] in out:
                out[x["id"]]["questions"].append(f"q{n}")
                continue
            r = raw[x["id"]]
            s = by_url[r["url"]]
            out[x["id"]] = {"type": "quotation", "id": x["id"], "text": x["quote"], "questions": [f"q{n}"], "source": s["id"], "url": x["url"], "place": x["place"],
                            "start": r["start"], "end": r["end"], "published": s["published"], "retrieved_on": s["retrieved_on"], "kind": s["kind"],
                            "language": s["language"], "careful": x["careful"], "cut": x["cut"], "differs_from": x["differs_from"]}
    return list(out.values())


def _confidence(c: Mapping, claims: Sequence[Mapping], copies: Sequence[set]) -> dict:
    """low or medium. High needs a person, so the program never gives it. One site is one voice; the same words elsewhere are a copy."""
    here = site(c["url"])
    others = [o for o in claims if site(o["url"]) != here and {here, site(o["url"])} not in copies and set(o["questions"]) & set(c["questions"])]
    mine = [a for a in amounts(c["text"], c["language"]) if a.what != "year"]
    meets = sorted({site(o["url"]) for o in others for a in mine for b in amounts(o["text"], o["language"]) if a.what == b.what and _meet(a, b)})
    against = [text for bad, text in ((c["differs_from"], "another source differs"), (c["careful"], "the source itself words it carefully"), (c["cut"], "the sentence may be cut"),
                                      (c["kind"] in (SOCIAL, COMMENTARY, UNKNOWN), f"the kind of source is {c['kind']}")) if bad]
    if meets:
        voices = f"{', '.join(meets)} gives an amount that fits; whether both speak of the same thing was not judged"
    elif others:
        voices = "one voice: other sites speak about the same question, but nothing shows that they say the same"
    else:
        voices = "one voice: only this site was found for the question"
    copied = ["the same words stand on another site, which counts as a copy and not as a second voice"] if any(here in g for g in copies) else []
    level = "medium" if not against and (meets or c["kind"] in (PRIMARY, ACADEMIC)) else "low"
    return {"level": level, "reason": "; ".join([*against, voices, *copied]) + "; no person has checked it"}


def _ago(when: dt.date | None, today: dt.date) -> str:
    return "age not known" if when is None else f"{(today - when).days} day(s) before this package" if when <= today else "dated after this package"


def _why_now(topic: Mapping, today: dt.date) -> list[dict]:
    """Only what the topic brings along. A part without a value is named as missing."""
    out = []
    if topic.get("state"):
        first, last = day(topic.get("first_published")), day(topic.get("last_published"))
        out.append(analysis(f"State: {topic['state']}. {topic.get('state_reason') or 'no reason given'}", "topic_radar",
                            age=f"first item {_ago(first, today)}; last item {_ago(last, today)}"))
    for p in topic.get("score_parts") or []:
        if isinstance(p, Mapping):
            known = isinstance(p.get("value"), (int, float))
            out.append(analysis(f"{p.get('name')}: " + (f"{p['value']:g} of 1. {p.get('why') or ''}".strip() if known else f"not known. {p.get('missing') or p.get('why') or ''}".strip()),
                                "topic_radar", evidence=[str(e) for e in p.get("evidence") or []]))
    for s in topic.get("signals") or []:
        if not isinstance(s, Mapping):
            continue
        when = day(s.get("day") or s.get("recent_to") or s.get("fetched_on"))
        name = " ".join(str(s[k]) for k in ("name", "source", "subject") if s.get(k)) or "signal"
        if s.get("value") is not None:
            text = f"{name}: {'at least ' * bool(s.get('at_least'))}{s['value']} {s.get('unit') or ''}".strip()
        elif s.get("recent_total") is not None:
            text = f"{name}: {s['recent_total']} {s.get('unit') or ''} from {s.get('recent_from')} to {s.get('recent_to')}, before that {s.get('before_total')}; {s.get('state')}"
        else:
            text = f"{name}: no number. {s.get('state') or ''} {s.get('reason') or ''}".strip()
        what = f" (counted: {s['counted']})" if s.get("counted") else ""
        out.append(analysis(text + what, str(s.get("counted_by") or "not stated"), age=_ago(when, today)))
    return out or [analysis("The topic brings no signal along, so nothing is known about why now.")]


def _context(topic: Mapping, claims: Sequence[Mapping], sources: Sequence[Mapping], today: dt.date) -> list[dict]:
    items = topic.get("items") or []
    copies = sum(bool(x.get("copy_of")) for x in items)
    out = [analysis(f"The topic was seen in {len(items)} item(s) from {topic.get('independent_publishers', 'an unknown number of')} independent publisher(s); {copies} of them are copies. "
                    "Titles are leads, not evidence.", "topic_radar", titles=[{k: str(x.get(k) or "") for k in ("title", "publisher", "published", "url")} for x in items[:10]])]
    background = [s for s in sources if s["kind"] == REFERENCE]
    if background:
        out.append(analysis("Reference works for the background: " + ", ".join(f"{s['title']} ({s['site']})" for s in background), sources=[s["id"] for s in background]))
    return out


def _unknowns(topic: Mapping, report: Mapping, claims: Sequence[Mapping], sources: Sequence[Mapping], questions: Sequence[str], today: dt.date) -> list[dict]:
    out = [] if claims else [analysis("No source gave a quote. This package says nothing about the topic itself.", code="NO_CLAIMS")]
    for i, q in enumerate(questions, 1):
        mine = [c for c in claims if f"q{i}" in c["questions"]]
        if not mine:
            out.append(analysis(f"No source that was read answers: {q}", code="UNANSWERED", question=f"q{i}"))
        elif len({site(c["url"]) for c in mine}) == 1:
            out.append(analysis(f"Only one site speaks about: {q}", code="ONE_VOICE", question=f"q{i}"))
    news = topic.get("state") in ("breaking", "temporary_spike", "emerging")
    for s in sources:
        when = day(f"{s['published']}-01-01"[:10]) if s["published"] else None
        if not s["published"]:
            out.append(analysis(f"No date is stated, so its age is unknown: {s['title'] or s['url']}", code="UNDATED", source=s["id"]))
        elif when and (today - when).days > (OLD_NEWS_DAYS if news else OLD_AFTER_YEARS * 365.25):
            out.append(analysis(f"Old source ({s['published']}), look for something newer: {s['title'] or s['url']}", code="OLD", source=s["id"]))
    failed = [x for x in report["not_read"] if x["state"] == "failed"]
    out += [analysis(f"Could not be used: {x['title'] or x['url']}. {x['reason']}", code="SOURCE_FAILED", url=x["url"]) for x in failed]
    rest = len(report["not_read"]) - len(failed)
    if rest:
        out.append(analysis(f"{rest} further source(s) were found but not opened, or gave no matching sentence. research/report.md lists them.", code="NOT_QUOTED"))
    out += [analysis(x, code="TO_CHECK") for x in report["to_check"] if x.startswith("The search was incomplete")]
    return out + [analysis(str(x), "topic_radar", code="TOPIC") for x in topic.get("unknown") or []]


def _freshness(topic: Mapping, sources: Sequence[Mapping], quoted: set, today: dt.date) -> dict:
    dated = sorted((s["published"], s["id"]) for s in sources if s["id"] in quoted and s["published"])
    days = RENEW_AFTER_DAYS.get(topic.get("state"), 30)
    return {**analysis(f"Renew after {days} day(s): a rule by the state of the topic ({topic.get('state') or 'not known'}), not a measurement."),
            "made_on": today.isoformat(), "renew_on": (today + dt.timedelta(days=days)).isoformat(),
            "newest_source": {"published": dated[-1][0], "source": dated[-1][1]} if dated else None, "oldest_source": {"published": dated[0][0], "source": dated[0][1]} if dated else None,
            "undated_sources": sorted(s["id"] for s in sources if s["id"] in quoted and not s["published"])}
