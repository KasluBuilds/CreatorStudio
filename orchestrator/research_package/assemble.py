"""The package itself, joined from the choice and the research report. Every line that states something has a type.

quotation: words of a stored page. paraphrase: written by a named person. analysis: what the program or the radar counted,
with the rule. suggestion: an idea by a simple rule, tied to the quotes or questions it comes from.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Mapping, Sequence

from research.safety import AUTHOR_MAX, sanitize_text
from source_reading.kinds import ACADEMIC, COMMENTARY, PRIMARY, REFERENCE, SOCIAL, UNKNOWN
from source_reading.statements import HOW_MUCH, _asked_size, _meet, amounts, states_a_number, stems
from source_reading.web import site

from . import suggest
from .choice import day

SCHEMA = "research_package.package/1"
NOTE = ("Nobody has checked whether the quotes are true or answer the question; they were found by matching words. A suggestion is an idea, not a fact. "
        "Nothing here is a line to speak.")
OLD_AFTER_YEARS = 5
PDF_PROPERTIES = "properties of the PDF file"          # as source_reading.extract names them
RENEW_AFTER_DAYS = {"breaking": 1, "temporary_spike": 3, "emerging": 7, "weak_signal": 14, "not_enough_history": 14, "established": 60, "evergreen": 180}
KEY_PER_QUESTION = 4                     # as many as a section of the outline takes
ASKED = {"temperature": r"temperat\w*|how (?:hot|warm|cold)|stupnj\w*",
         "length": r"how long (?:is|are|was|were)",
         "time": r"how long|how many (?:days|weeks|months|hours|minutes)|koliko (?:dugo|traje|dana|tjedana|mjeseci|sati|minuta)",
         "pH": r"ph", "number": HOW_MUCH.pattern, "share": r"humidity|percentage|what share|vlag\w*|vlažnost\w*|post(?:o|ot\w*)"}
OLD_NEWS_DAYS = 30                      # for a topic whose state is breaking, temporary_spike or emerging


def analysis(text: str, by: str = "program", **more) -> dict:
    return {"type": "analysis", "by": by, "text": text, **more}


def package(choice: Mapping, report: Mapping, reading: Mapping, language: str, now: dt.datetime, found: Mapping = {}) -> dict:
    """`found`: address -> its entry in the search report. `report`: source_reading.build_report. Only quotes that it found again on the stored pages come in."""
    topic, questions, today = choice["topic"], choice["questions"], now.date()
    sources = [_source(s, i, found) for i, s in enumerate(report["sources"], 1)]
    claims, same = _claims(report, reading, sources)
    conflicts = _conflicts(report, {c["id"]: c for c in claims}, same)
    disputes = [d for d in conflicts if d["close"]]
    copies = [set(x["sites"]) for x in report["same_words"]]
    _choose_key(claims, questions, topic["title"], {s["id"]: s for s in sources})
    for c in claims:
        c["confidence"] = _confidence(c, claims, copies)
    quoted = {c["source"] for c in claims}
    primary = [s["id"] for s in sources if s["kind"] == PRIMARY and s["id"] in quoted]
    return {
        "schema": SCHEMA, "note": NOTE, "made_at": now.isoformat(timespec="seconds"), "language": language, "status": "has_quotes" if claims else "no_quotes",
        "topic": {"title": topic["title"], **{k: str(topic.get(k) or "") for k in ("id", "category", "state")}},
        "choice": {k: choice[k] for k in ("chosen_by", "chosen_at", "angle", "audience", "central_idea")},
        "questions": [{"id": f"q{i + 1}", "text": q, "asked_by": choice["chosen_by"]} for i, q in enumerate(questions)],
        "why_now": _why_now(topic, today), "claims": claims, "sources": sources,
        "source_groups": {"primary": primary, "supporting": [s["id"] for s in sources if s["id"] in quoted and s["id"] not in primary],
                          "note": "primary: only what the address rules or the index call an official or government source. A scholarly work stays 'academic', "
                                  "because whether it is the original study was not established."},
        "conflicts": conflicts, "context": _context(topic, sources),
        "unknowns": _unknowns(topic, report, claims, sources, questions, today),
        "directions": suggest.directions(questions, claims, disputes, language),
        "visuals": suggest.visuals(questions, claims, disputes, language),
        "risks": suggest.risks(questions, claims, choice, language), "freshness": _freshness(topic, sources, quoted, today)}


def mended(reading: Mapping, found: Mapping) -> dict:
    """The reading without authors that only the properties of a PDF name: that is often whoever saved the file. The index
    is asked instead; when it names nobody, there is no author, and the name in the file stays as a note."""
    sources = []
    for s in reading["sources"]:
        origin = dict(s.get("came_from") or {})
        if origin.get("authors") == PDF_PROPERTIES and s["authors"]:
            listed = [sanitize_text(a, AUTHOR_MAX) for a in found.get(s["url"], {}).get("authors") or () if isinstance(a, str)]
            unknown = [a for a in s["authors"] if a.casefold() not in {x.casefold() for x in listed}]
            note = f"according to the file's properties the author is {', '.join(unknown)}; not taken over, because nothing else names this author"
            origin.update(authors="the index that found it") if listed else origin.pop("authors")
            s = {**s, "authors": listed, "came_from": origin, "notes": [*(s.get("notes") or ()), *([note] if unknown else [])]}
        sources.append(s)
    return {**reading, "sources": sources}


def _date(kind: str, published: str | None, modified: str | None) -> str:
    """The date with its name. What an encyclopaedia states as published is the day the article was created."""
    if modified and modified[:10] >= (published or "") and (kind == REFERENCE or modified[:10] != published):
        return f"changed {modified[:10]}" if kind == REFERENCE or not published else f"published {published}, changed {modified[:10]}"
    if not published:
        return "no date"
    return f"created {published}, last change not stated" if kind == REFERENCE else f"published {published}"


def _source(s: Mapping, n: int, found: Mapping) -> dict:
    title, listed = s["title"], str(found.get(s["url"], {}).get("title") or "")
    if stems(listed) and not stems(listed) & stems(title):          # some journals give every page the name of the journal
        title = listed
    return {"id": f"src{n}", "title": title, "url": s["final_url"], "site": site(s["final_url"]),
            "publisher": s.get("publisher") or "", "authors": list(s.get("authors") or ()),
            "published": s["published"], "modified": s.get("modified"),
            "dated": _date(s.get("kind") or UNKNOWN, s["published"], s.get("modified")), "retrieved_on": s["retrieved_on"], "language": s.get("language") or "",
            "kind": s.get("kind") or UNKNOWN, "kind_reason": s.get("kind_reason") or "", "stated_by": dict(s.get("came_from") or {}),
            "notes": list(s.get("notes") or ()),
            "file": s["file"], "text_sha256": s["text_sha256"]}


def _claims(report: Mapping, reading: Mapping, sources: Sequence[Mapping]) -> tuple[list[dict], dict[str, str]]:
    """The claims, and for every quote the id it is listed under: a sentence that a page repeats is one claim."""
    raw, by_url = {s["id"]: s for s in reading["statements"]}, {s["url"]: s for s in sources}
    out: dict[str, dict] = {}
    first: dict[tuple, str] = {}
    same: dict[str, str] = {}
    for n, q in enumerate(report["questions"], 1):
        for x in q["quotes"]:
            r = raw[x["id"]]
            s = by_url[r["url"]]
            name = same[x["id"]] = first.setdefault((s["id"], x["quote"]), x["id"])
            if name in out:
                if f"q{n}" not in out[name]["questions"]:
                    out[name]["questions"].append(f"q{n}")
                continue
            out[name] = {"type": "quotation", "id": name, "text": x["quote"], "questions": [f"q{n}"], "source": s["id"], "url": x["url"],
                         "place": x["place"], "start": r["start"], "end": r["end"], "published": s["published"], "dated": s["dated"],
                         "retrieved_on": s["retrieved_on"], "kind": s["kind"], "language": s["language"], "careful": x["careful"],
                         "cut": x["cut"], "differs_from": []}
    return list(out.values()), same


def _conflicts(report: Mapping, claims: Mapping[str, dict], same: Mapping[str, str]) -> list[dict]:
    """All of them, both sides. `close`: the sentences share half of their words, so they probably speak of the same thing.
    Only a close one is a dispute for the video; two studies with different yields are not."""
    out, seen = [], set()
    for d in report["conflicts"]:
        a, b = claims[same[d["first"]]], claims[same[d["second"]]]
        if (d["what"], a["id"], b["id"]) in seen:
            continue
        seen.add((d["what"], a["id"], b["id"]))
        wa, wb = stems(a["text"]), stems(b["text"])
        close = len(wa & wb) >= 3 and len(wa & wb) >= 0.5 * min(len(wa), len(wb))
        if close:
            for x, y in ((a, b), (b, a)):
                x["differs_from"] += [y["id"]] * (y["id"] not in x["differs_from"])          # they may differ in two things
        out.append(analysis(f"The sources differ about: {d['what']}. " +
                            (d["note"] if close else "They share few words, so they probably speak of different things."), close=close,
                            claims=[a["id"], b["id"]],
                            sides=[{"claim": c["id"], "quote": c["text"], "source": c["source"], "dated": c["dated"]} for c in (a, b)]))
    return sorted(out, key=lambda x: not x["close"])


def _choose_key(claims: list[dict], questions: Sequence[str], topic: str, sources: Mapping[str, Mapping]) -> None:
    """Sets `key_for`: the questions a quote is most likely to help with. Counting words, not understanding.

    A question that asks for a temperature, a time, a share or a pH needs a quote that states one; for "how large" or "how many" a
    quote with a number goes first, but none is left out, because a number can be written in many ways. Then words shared with the
    question, then with the topic, a stated amount and the kind of source; a sentence that only cites another work, and a site
    that is already there, step back. Disputed quotes always stay."""
    about, order = stems(topic), {}
    for c in claims:
        c["key_for"], c["not_mentioned"] = [], []
    for i, q in enumerate(questions, 1):
        wanted, size, left, taken = asked_amounts(q), _asked_size(q), [], []
        for c in claims:
            if f"q{i}" not in c["questions"]:
                continue
            if c["differs_from"]:
                c["key_for"].append(f"q{i}")
                taken.append(c)
                continue
            if wanted:                                   # a temperature, but of what?
                rest = re.findall(r"[^\W\d_]{4,}", _ASKED.sub(" ", q))
                c["not_mentioned"] = [w for w in rest if stems(w) and not stems(w) & (stems(c["text"]) | about)]
            if wanted <= {"number"} or wanted & _stated(c, size):
                words, title = stems(c["text"]), stems(sources[c["source"]]["title"])
                named = 2 * len(words & (stems(q) - about)) + min(1, len(words & about))
                if "number" in wanted:                       # the size word is no subject; the size that was asked for goes before any other number
                    named = len(words & stems(HOW_MUCH.sub(" ", q))) + (3 * bool(size[0].search(c["text"])) if size else 0) + 4 * ("number" in _stated(c, size))
                left.append((named + min(2, len(title & about)) + (c["kind"] in (PRIMARY, ACADEMIC))
                             + ("number" not in wanted and any(a.what != "year" for a in amounts(c["text"], c["language"]))) - 2 * bool(_CITES.search(c["text"])), c))
        while left and len(taken) < KEY_PER_QUESTION:
            best = max(left, key=lambda x: x[0] - 2 * sum(site(t["url"]) == site(x[1]["url"]) for t in taken))
            left.remove(best)
            taken.append(best[1])
            order.setdefault(best[1]["id"], len(taken))
            best[1]["key_for"].append(f"q{i}")
    claims.sort(key=lambda c: (not c["key_for"], c["questions"][0], order.get(c["id"], 0)))        # the best first


_CITES = re.compile(r"\bet al\b|\([^()]*\b(?:19|20)\d\d[a-z]?\)|^\W*[Cc]itation:|\b[Rr]etrieved (?:\d{1,2} [A-Z][a-z]+|[A-Z][a-z]+ \d{1,2},) 20\d\d")
_ASKED = re.compile(rf"(?<!\w)(?:{'|'.join(ASKED.values())})(?!\w)", re.I)


def asked_amounts(question: str) -> set[str]:
    found = {what for what, words in ASKED.items() if re.search(rf"(?<!\w)(?:{words})(?!\w)", question, re.I)}
    return found - {"number"} or found                   # "how long" asks for a time, not for any number


_NUMBERS = {False: r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty",
            True: r"dva|dvije|tri|četiri|pet|šest|sedam|osam|devet|deset|(?:jeda|dva|tri|četr|pet|šes|sedam|osam|devet)naest|(?:dva|tri|četr|pe|šez|sedam|osam|deve)deset|sto"}
_OFTEN = {False: r"half|once|(?:every|each|per|an?) (?:hour|day|week|month|year)|hourly|daily|weekly|monthly|yearly|annually",
          True: r"pola|jednom|svak\w+ (?:sat|dan|tjedan|mjesec|godin)\w*|dnevno|tjedno|mjesečno|godišnje"}
_IN_WORDS = {hr: re.compile(rf"\b(?:{_NUMBERS[hr]}|{_OFTEN[hr]})\b", re.I) for hr in (False, True)}
_UNIT_OF_TIME = r"(?:minut(?:es?|[aeu])?|hours?|days?|weeks?|months?|years?|sat[ai]?|dana?|tjed(?:an|na|ana)|mjesec[ai]?|godin[aeu])"
# how long something takes; not when it was ("many years ago", "prije tri godine", "one day the bag was empty")
_TIME = re.compile(rf"\b(?:(?!(?-i:One) day\b)(?:an?|one|half an?|(?:a )?few|several|many|a couple of|jedan|jednu|pola|nekoliko|par|desetak|petnaestak|dvadesetak|{_NUMBERS[False]}|{_NUMBERS[True]})"
                   r"(?:[\s-]+(?:to|or|do|ili)[\s-]+\w+)?(?:[\s-]+(?:and a half|i pol|full|whole|pun[aeiu]h?|cijel\w+))?[\s-]+" + _UNIT_OF_TIME +
                   r"|(?:mjesec|tjedan|godinu) dana|sat vremena|overnight|preko noći)\b(?! (?:ago|back|later|earlier|kasnije|ranije|fraction|hole|out)\b)", re.I)


_PRIJE = re.compile(rf"\bprije (?:\w+ ){{1,4}}?{_UNIT_OF_TIME}\b", re.I)


def _stated(c: Mapping, size) -> set[str]:
    kinds = {a.what for a in amounts(c["text"], c["language"])} | ({"time"} if _TIME.search(_PRIJE.sub(" ", c["text"])) else set())
    return kinds | ({"number"} if states_a_number(c["text"]) or _IN_WORDS[c["language"].lower().startswith("hr")].search(c["text"]) or size and kinds & size[1] else set())


def _fits(a: Mapping, b: Mapping) -> bool:
    """Amounts of one kind that meet, in sentences that share words. "50 to 75 %" of water and "53 %" of yield do not fit."""
    wa, wb = stems(a["text"]), stems(b["text"])
    return len(wa & wb) >= 3 and len(wa & wb) >= 0.3 * min(len(wa), len(wb)) and any(
        x.what == y.what != "year" and _meet(x, y) for x in amounts(a["text"], a["language"]) for y in amounts(b["text"], b["language"]))


def _confidence(c: Mapping, claims: Sequence[Mapping], copies: Sequence[set]) -> dict:
    """low or medium. High needs a person, so the program never gives it. One site is one voice; the same words elsewhere are a copy."""
    here = site(c["url"])
    others = [o for o in claims if site(o["url"]) != here and {here, site(o["url"])} not in copies
              and set(o["key_for"]) & set(c["questions"])]
    meets = sorted({site(o["url"]) for o in others if _fits(c, o)})
    against = [text for bad, text in ((not c["key_for"], "a weaker match with the question"),
                                      (c["differs_from"], "another source differs"),
                                      (c["not_mentioned"], f"it does not mention: {', '.join(c['not_mentioned'])}"),
                                      (c["careful"], "the source itself words it carefully"), (c["cut"], "the sentence may be cut"),
                                      (c["kind"] in (SOCIAL, COMMENTARY, UNKNOWN), f"the kind of source is {c['kind']}")) if bad]
    if meets:
        voices = f"{', '.join(meets)} gives an amount that fits; whether both speak of the same thing was not judged"
    elif others:
        voices = "one voice: other sites speak about the same question, but nothing shows that they say the same"
    else:
        voices = "one voice: no other site has a key quote for the question"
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
            out.append(analysis(f"{p.get('name')}: " + (f"{p['value']:g} of 1. {p.get('why') or ''}".strip() if known else
                                                              f"not known. {p.get('missing') or p.get('why') or ''}".strip()),
                                "topic_radar", evidence=[str(e) for e in p.get("evidence") or []]))
    for s in topic.get("signals") or []:
        if not isinstance(s, Mapping):
            continue
        when = day(s.get("day") or s.get("recent_to") or s.get("fetched_on"))
        name = " ".join(str(s[k]) for k in ("name", "source", "subject") if s.get(k)) or "signal"
        if s.get("value") is not None:
            text = f"{name}: {'at least ' * bool(s.get('at_least'))}{s['value']} {s.get('unit') or ''}".strip()
        elif s.get("recent_total") is not None:
            text = (f"{name}: {s['recent_total']} {s.get('unit') or ''} from {s.get('recent_from')} to {s.get('recent_to')}, "
                    f"before that {s.get('before_total')}; {s.get('state')}")
        else:
            text = f"{name}: no number. {s.get('state') or ''} {s.get('reason') or ''}".strip()
        what = f" (counted: {s['counted']})" if s.get("counted") else ""
        out.append(analysis(text + what, str(s.get("counted_by") or "not stated"), age=_ago(when, today)))
    return out or [analysis("The topic brings no signal along, so nothing is known about why now.")]


def _context(topic: Mapping, sources: Sequence[Mapping]) -> list[dict]:
    items = topic.get("items") or []
    copies = sum(bool(x.get("copy_of")) for x in items)
    out = [analysis(f"The topic was seen in {len(items)} item(s) from {topic.get('independent_publishers', 'an unknown number of')} independent publisher(s); "
                    f"{copies} of them are copies. Titles are leads, not evidence.", "topic_radar",
                    titles=[{k: str(x.get(k) or "") for k in ("title", "publisher", "published", "url")} for x in items[:10]])]
    background = [s for s in sources if s["kind"] == REFERENCE]
    if background:
        out.append(analysis("Reference works for the background: " + ", ".join(f"{s['title']} ({s['site']})" for s in background),
                            sources=[s["id"] for s in background]))
    return out


def _unknowns(topic: Mapping, report: Mapping, claims: Sequence[Mapping],
              sources: Sequence[Mapping], questions: Sequence[str], today: dt.date) -> list[dict]:
    out = [] if claims else [analysis("No source gave a quote. This package says nothing about the topic itself.", code="NO_CLAIMS")]
    for i, q in enumerate(questions, 1):
        mine = [c for c in claims if f"q{i}" in c["questions"]]
        if not mine:
            out.append(analysis(f"No source that was read answers: {q}", code="UNANSWERED", question=f"q{i}"))
            continue
        key = [c for c in mine if f"q{i}" in c["key_for"]]
        if not key:
            out.append(analysis(f"Quotes touch it, but none states what is asked ({', '.join(sorted(asked_amounts(q)))}): {q}",
                                code="NOT_STATED", question=f"q{i}"))
            continue
        if asked_amounts(q) == {"number"}:
            if not any("number" in _stated(c, _asked_size(q)) for c in key):
                out.append(analysis(f"No number was seen in the key quotes; read them, it can be written in another way: {q}", code="NUMBER_NOT_SEEN", question=f"q{i}"))
        elif all(c["not_mentioned"] for c in key):
            out.append(analysis(f"A quote states a {' or '.join(sorted(asked_amounts(q)))}, but none mentions: "
                                f"{', '.join(key[0]['not_mentioned'])}. It is probably no answer to: {q}",
                                code="PERHAPS_NO_ANSWER", question=f"q{i}"))
        if len({site(c["url"]) for c in key}) == 1:
            out.append(analysis(f"Only one site has a key quote for: {q}", code="ONE_VOICE", question=f"q{i}"))
    news = topic.get("state") in ("breaking", "temporary_spike", "emerging")
    for s in sources:
        if s["id"] not in {c["source"] for c in claims if c["key_for"]}:
            continue
        newest = _dated(s)
        when = day(f"{newest}-01-01"[:10])
        if not newest:
            out.append(analysis(f"No date is stated, so its age is unknown: {s['title'] or s['url']}", code="UNDATED", source=s["id"]))
        elif when and (today - when).days > (OLD_NEWS_DAYS if news else OLD_AFTER_YEARS * 365.25):
            out.append(analysis(f"Old source ({newest}), look for something newer: {s['title'] or s['url']}", code="OLD", source=s["id"]))
    failed = [x for x in report["not_read"] if x["state"] == "failed"]
    out += [analysis(f"Could not be used: {x['title'] or x['url']}. {x['reason']}", code="SOURCE_FAILED", url=x["url"]) for x in failed]
    rest = len(report["not_read"]) - len(failed)
    if rest:
        out.append(analysis(f"{rest} further source(s) were found but not opened, or gave no matching sentence. research/report.md lists them.",
                            code="NOT_QUOTED"))
    out += [analysis(x, code="TO_CHECK") for x in report["to_check"] if x.startswith("The search was incomplete")]
    return out + [analysis(str(x), "topic_radar", code="TOPIC") for x in topic.get("unknown") or []]


def _dated(s: Mapping) -> str:
    """The last day the page states about itself: an encyclopaedia article from 2005 that was changed this year is not old."""
    return max(s["published"] or "", s["modified"] or "")[:10]


def _freshness(topic: Mapping, sources: Sequence[Mapping], quoted: set, today: dt.date) -> dict:
    dated = sorted((_dated(s), s["id"]) for s in sources if s["id"] in quoted and _dated(s))
    days = RENEW_AFTER_DAYS.get(topic.get("state"), 30)
    return {**analysis(f"Renew after {days} day(s): a rule by the state of the topic ({topic.get('state') or 'not known'}), not a measurement."),
            "made_on": today.isoformat(), "renew_on": (today + dt.timedelta(days=days)).isoformat(),
            "newest_source": {"dated": dated[-1][0], "source": dated[-1][1]} if dated else None,
            "oldest_source": {"dated": dated[0][0], "source": dated[0][1]} if dated else None,
            "undated_sources": sorted(s["id"] for s in sources if s["id"] in quoted and not _dated(s))}
