"""One report of a research run: question, quotes, where sources differ, what stayed open, and what a person must check.

It joins what is there and judges nothing. Every quote is compared with the stored page again when the report is built; one
that is not there word for word is left out and named. What a search engine or an index said about a page is never quoted.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Mapping

from research.safety import md_code, md_escape as e, sanitize_text

from .kinds import COMMENTARY, REFERENCE, SOCIAL, UNKNOWN
from .reading import FETCHED, READ, Reading, load_page, page_problem, place
from .statements import Statement, holds
from .web import ReadError, check_url, site

SCHEMA = "source_reading.report/1"
NOTE = ("Quotes found by matching words. Nobody has judged whether they are true, whether they answer the question, or whether the "
        "sources are right. Sources that agree are not proof.")
_QUOTE_MAX = 1200
_NO_PAGE = "no stored page"


def build_report(reading: Reading | Mapping, folder: str | os.PathLike, *, found: Mapping | None = None, today: dt.date | None = None) -> dict:
    """`reading`: what `read_sources` returned, or its saved form. `folder`: the stored pages. `found`: the report of
    `research_providers`, so that failed searches and sources that were never opened are named too."""
    r = reading.to_dict() if isinstance(reading, Reading) else reading
    sources = {s["final_url"]: s for s in r["sources"] if s["state"] == READ}
    pages = {url: load_page(Path(folder) / Path(s["file"]).name) for url, s in sources.items()}
    quotes, refused = {}, []
    for s in r["statements"]:
        why = _wrong(s, sources.get(s["url"]), pages.get(s["url"]))
        if why == _NO_PAGE:
            why = page_problem(Path(folder) / Path(sources[s["url"]]["file"]).name)
        if why:
            refused.append({"id": s["id"], "url": s["url"], "reason": why})
        else:
            quotes[s["id"]] = _quote(s, sources[s["url"]])
    conflicts = [{**{k: d[k] for k in ("kind", "what", "first", "second", "note")}} for d in r["differences"] if d["first"] in quotes and d["second"] in quotes]
    for d in conflicts:
        quotes[d["first"]]["differs_from"].append(d["second"])
        quotes[d["second"]]["differs_from"].append(d["first"])
    asked = list(r["questions"]) or [r["topic"]]
    numbers = {s["id"]: s["questions"] for s in r["statements"]}
    questions = [{"question": q, "quotes": [quotes[i] for i in quotes if n in numbers[i]]} for n, q in enumerate(asked)]
    known = {s["url"] for s in r["sources"]}
    not_read = [{"url": s["url"], "title": s["title"], "state": s["state"], "reason": s["reason"]} for s in r["sources"] if s["state"] != READ]
    not_read += [{"url": x["url"], "title": x.get("title", ""), "state": "found", "reason": "found, but never given to the reader"}
                 for x in (found or {}).get("sources", ()) if x["url"] not in known and _plain(x["url"]) not in known]
    out = {"schema": SCHEMA, "topic": r["topic"], "made_on": (today or dt.date.today()).isoformat(), "note": NOTE, "questions": questions,
           "conflicts": conflicts, "same_words": _same_words(list(quotes.values())), "unanswered": [q["question"] for q in questions if not q["quotes"]], "sources": [s for s in r["sources"] if s["state"] == READ],
           "not_read": not_read, "quotes_left_out": refused,
           "searches": {"status": found["status"], "made": len(found.get("searches", ())), "planned": found.get("searches_planned"),
                        "budget_exhausted": bool(found.get("budget_exhausted")), "failures": list(found["failures"]), "queries": list(found.get("queries", ()))} if found else None,
           "requests": r["requests"], "retries": r.get("retries", 0)}
    out["to_check"] = _to_check(out, quotes)
    return out


def _same_words(quotes: list[Mapping]) -> list[dict]:
    """Quotes on different sites with the same words, or of which one contains the other: probably one text that was passed on."""
    words = [(q, f" {' '.join(re.findall(r'[^\W_]+', q['quote'].casefold()))} ") for q in quotes]
    out = []
    for i, (a, wa) in enumerate(words):
        for b, wb in words[i + 1:]:
            if site(a["url"]) != site(b["url"]) and (wa in wb or wb in wa):
                out.append({"first": a["id"], "second": b["id"], "sites": [site(a["url"]), site(b["url"])]})
    return out


def _origins(quotes: list[Mapping], same: list[Mapping]) -> list[set[str]]:
    """The sites of these quotes; sites that share words of the report count together."""
    groups = [{x} for x in dict.fromkeys(site(q["url"]) for q in quotes)]
    for pair in same:
        joined = [g for g in groups if g & set(pair["sites"])]
        if len(joined) > 1:
            groups = [g for g in groups if g not in joined] + [set().union(*joined)]
    return groups


def _plain(url: str) -> str:
    """The form in which the reader keeps an address."""
    try:
        return check_url(url)
    except ReadError:
        return url


def _wrong(s: Mapping, source: Mapping | None, page: Mapping | None) -> str:
    if source is None:
        return "its source is not among the sources that were read"
    if page is None:
        return _NO_PAGE
    if page["final_url"] != s["url"]:
        return "the stored page belongs to another address"
    try:
        same = bool(s["quote"]) and 0 <= s["start"] < s["end"] and holds(Statement(s["id"], s["url"], s["quote"], s["start"], s["end"], s["text_sha256"], ()), page["text"])
    except (TypeError, KeyError):
        same = False
    return "" if same else "these words are not at this place of the stored page"


def _quote(s: Mapping, source: Mapping) -> dict:
    return {"id": s["id"], "quote": s["quote"], "url": s.get("part_url") or s["url"], "place": f"{place(s)}characters {s['start']}-{s['end']} of the stored text",
            "page": s.get("page"), "title": source["title"], "authors": list(source.get("authors", ())), "publisher": source.get("publisher", ""),
            "published": source["published"], "modified": source.get("modified"), "retrieved_on": source["retrieved_on"], "kind": source.get("kind", UNKNOWN),
            "careful": bool(s.get("careful")), "cut": bool(s.get("cut")), "differs_from": []}


def _to_check(report: Mapping, quotes: Mapping[str, Mapping]) -> list[str]:
    """What the program can see that it cannot know."""
    out = []
    if quotes:
        out.append(f"Read each of the {len(quotes)} quote(s) at its source: does it answer the question, and under which conditions is it true?")
    out += [f"The sources differ about {d['what']}: read {d['first']} and {d['second']} and decide, or say that both exist." for d in report["conflicts"]]
    for q in report["questions"]:
        origins = _origins(q["quotes"], report["same_words"])
        if len(origins) == 1:
            sites = sorted(origins[0])
            out.append((f"Only one site ({sites[0]}) says" if len(sites) == 1 else f"Probably only one origin ({' and '.join(sites)} use the same words) says") +
                       f" something about: {q['question']}")
        if q["quotes"] and all(x["kind"] in (SOCIAL, COMMENTARY, UNKNOWN) for x in q["quotes"]):
            out.append(f"No source of an established reliable kind says something about: {q['question']}")
    out += [f"The same words on {d['sites'][0]} and {d['sites'][1]} ({d['first']}, {d['second']}): probably one origin, not two sources." for d in report["same_words"]]
    cut = [i for i, x in quotes.items() if x["cut"]]
    if cut:
        out.append(f"Perhaps cut by a page or column break, read the whole sentence in the PDF: {', '.join(cut)}")
    out += [f"No answer was found: {q}" for q in report["unanswered"]]
    for s in report["sources"]:
        missing = [name for name, value in (("author", s.get("authors")), ("publisher", s.get("publisher")), ("date", s["published"] or s.get("modified")),
                                            ("kind of source", s.get("kind", UNKNOWN) != UNKNOWN)) if not value]
        if missing:
            out.append(f"Not stated by the source, find out yourself: {', '.join(missing)} of {s['title'] or s['url']}")
        out += [f"{s['title'] or s['url']}: {n}" for n in s.get("notes", ())]
    if report["quotes_left_out"]:
        out.append(f"{len(report['quotes_left_out'])} quote(s) were left out because the stored page no longer shows them. Read the sources again.")
    if report["searches"] and _incomplete(report["searches"]):
        out.append(f"The search was incomplete ({_incomplete(report['searches'])}): there may be more sources.")
    if not quotes:
        out.append("No source gave a quote. This report says nothing about the topic.")
    return out


def _incomplete(s: Mapping) -> str:
    """What is missing in the search, or "" when it was whole."""
    names = Counter(f["provider"] or "query" for f in s["failures"] if f["provider"] != "cache")       # an answer that could not be kept is still an answer
    fewer = s["planned"] is not None and s["made"] < s["planned"]
    parts = [f"{s['made']} of {s['planned']} searches were made"] * fewer + ["the limit of the run was reached"] * s["budget_exhausted"] + \
            [f"problems with {', '.join(f'{k}: {n}' for k, n in names.items())}"] * bool(names)
    return "; ".join(parts) or ("" if s["status"] in ("ok", "empty") else f"status {s['status']}")


def to_markdown(report: Mapping) -> str:
    """For a person. Text from outside is escaped, so a page cannot add headings or links."""
    def who(x):
        parts = [", ".join(x["authors"][:3]) + (" and others" if len(x["authors"]) > 3 else "") or "author not stated", x["publisher"] or "publisher not stated",
                 " and ".join([f"{'created' if x.get('kind') == REFERENCE else 'published'} {x['published']}"] * bool(x["published"]) + [f"changed {x['modified']}"] * bool(x["modified"])) or "date not stated", f"read {x['retrieved_on']}"]
        return "; ".join(e(p, 400) for p in parts)
    out = [f"# {e(report['topic']) or 'Research'}", "", f"> {report['note']}", ""]
    s = report["searches"]
    if s:
        missing = _incomplete(s)
        out += [f"**Search: {e(s['status'])}.** " + (f"Incomplete: {e(missing, 500)}." if missing else "Every planned search was made."), ""]
    for q in report["questions"]:
        out += [f"## {e(q['question'], 500)}", ""]
        if not q["quotes"]:
            out += ["No source that was read has a matching statement.", ""]
        for x in q["quotes"]:
            shown = sanitize_text(x["quote"], _QUOTE_MAX) == x["quote"]
            out += [f"- \"{e(x['quote'], _QUOTE_MAX)}\"" + ("" if shown else " (shown shortened or cleaned; the exact words are in report.json)"),
                    f"  - {e(x['title']) or 'no title'} ({x['kind']}); {who(x)}", f"  - {e(x['id'])}, {x['place']}, {md_code(x['url'])}"]
            if x["careful"]:
                out.append("  - the source itself words this carefully")
            if x["cut"]:
                out.append("  - a page or column break may have cut this sentence")
            if x["differs_from"]:
                out.append(f"  - DIFFERS from {', '.join(x['differs_from'])}")
        out.append("")
    if report["conflicts"]:
        out += ["## Where sources differ", "", *(f"- {e(d['what'])}: {d['first']} and {d['second']}. {e(d['note'], 500)}" for d in report["conflicts"]), ""]
    if report["unanswered"]:
        out += ["## Not answered", "", *(f"- {e(q, 500)}" for q in report["unanswered"]), ""]
    if report["to_check"]:
        out += ["## A person must check", "", *(f"- [ ] {e(x, 800)}" for x in report["to_check"]), ""]
    if report["sources"]:
        out += ["## Sources that were quoted", ""]
        for s in report["sources"]:
            out += [f"- {e(s['title']) or 'no title'}, {md_code(s['final_url'])}", f"  - {s.get('kind', UNKNOWN)}: {e(s.get('kind_reason') or 'no reason recorded', 400)}",
                    f"  - {who({'authors': [], 'publisher': '', 'modified': None, **s})}"]
        out.append("")
    if report["not_read"]:
        out += ["## Found, but nothing was quoted", "", *(f"- {e(s['title']) or 'no title'}, {md_code(s['url'])}: "
                f"{'read, but ' if s['state'] == FETCHED else ''}{e(s['reason'], 800)}" for s in report["not_read"]), ""]
    if report["quotes_left_out"]:
        out += ["## Quotes that were left out", "", *(f"- {e(x['id'])} ({md_code(x['url'])}): {x['reason']}" for x in report["quotes_left_out"]), ""]
    return "\n".join(out)


def save_report(report: Mapping, folder: str | os.PathLike) -> tuple[Path, Path]:
    """Writes report.json and report.md into `folder`; an earlier report there is replaced."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = folder / "report.json", folder / "report.md"
    for path, text in zip(paths, (json.dumps(report, ensure_ascii=False, indent=2) + "\n", to_markdown(report))):
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    return paths
