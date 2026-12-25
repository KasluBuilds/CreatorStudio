"""Reading a list of sources: every one ends in a stated condition, and everything taken from it can be looked up again."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from research.agent import BriefBuilder, ResearchAgent
from research.models import AudienceProfile, BriefType, ClaimKind, Source, TopicKind, Uncertainty, UncertaintyKind
from research.outputs import to_creative_director_packet
from research.providers import ProviderRegistry
from research.safety import AUTHOR_MAX, NOTE_MAX, PUBLISHER_MAX, TITLE_MAX, sanitize_text
from research.scoring import CreatorInterests
from research.sources import make_source, normalize_url, parse_partial_date

from .extract import extract
from .kinds import source_kind
from .language import agree
from .statements import Difference, Statement, differences, find_statements, stems
from .web import PDF, ReadError, Web, check_url, site

PAGE_SCHEMA = "source_reading.page/2"
RESULT_SCHEMA = "source_reading.result/1"
MAX_PARTS = 5                       # addresses of one article
_TEMPORARY = {"REQUEST_BUDGET", "TIME_BUDGET", "NETWORK_ERROR", "TIMEOUT", "RATE_LIMITED", "UNAVAILABLE", "ROBOTS_UNREADABLE"}
FOUND, FETCHED, READ, FAILED = "found", "fetched", "read", "failed"


@dataclass(frozen=True)
class SourceState:
    """`state`: found = known, not opened; failed = could or may not be opened (`reason`); fetched = its text is stored but
    nothing in it matched the questions; read = statements were taken from it. None of these means that it is right."""
    url: str
    title: str
    state: str
    reason: str = ""
    final_url: str = ""
    language: str = ""
    published: str | None = None
    retrieved_on: str | None = None
    text_sha256: str = ""
    file: str = ""                         # name of the stored page inside the folder
    statements: int = 0
    left_out: int = 0                      # hidden parts, sentences written for software, and sentences with a missing part (a formula)
    retracted: bool = False
    kind: str = "unknown"                  # primary, academic, journalism, reference, commentary, social, unknown
    kind_reason: str = ""
    authors: tuple[str, ...] = ()
    publisher: str = ""
    modified: str | None = None
    canonical: str = ""                    # the main address the page names for itself
    came_from: dict = field(default_factory=dict)          # author, publisher, dates, language, canonical -> who states it
    notes: tuple[str, ...] = ()            # what a person should know: pages left out, a part that is not free ...
    content_type: str = ""
    found_by: tuple[dict, ...] = ()        # searches that found it: provider, channel, words


@dataclass(frozen=True)
class Reading:
    topic: str
    questions: tuple[str, ...]
    sources: tuple[SourceState, ...]
    statements: tuple[Statement, ...]
    differences: tuple[Difference, ...]
    unanswered: tuple[str, ...]            # questions for which no source had a matching statement
    requests: int = 0
    retries: int = 0                       # of those requests, asked again after a refusal or silence

    def to_dict(self) -> dict:
        return {"schema": RESULT_SCHEMA, "note": "Quotes from pages, chosen by matching words. Nothing here is checked for truth, and no "
                "source is confirmed.", **asdict(self)}


def read_sources(sources: Iterable[Mapping | str], questions: Sequence[str], folder: str | os.PathLike, *, topic: str = "",
                 web: Web | None = None, limit: int = 12, today: dt.date | None = None) -> Reading:
    """`sources`: addresses, or entries of `research_providers` reports (url, title, retracted ...). Pages are stored in
    `folder` and used again from there, so a run that was stopped continues without asking the sites twice."""
    folder, web, today = Path(folder), web or Web(), today or dt.date.today()
    if isinstance(questions, str):
        questions = [questions]
    questions = tuple(sanitize_text(q, NOTE_MAX) for q in questions if str(q).strip())
    if not questions and not stems(topic):
        raise ValueError("give at least one question or a topic: without one nothing can be looked for")
    states: list[SourceState] = []
    found: list[Statement] = []
    seen: dict[str, str] = {}              # address as given, text hash, or address without its accidents -> the source it belongs to
    claimed: dict[str, str] = {}           # main address -> the first source that names it
    texts: dict[str, dict[str, int]] = {}  # source -> its blocks and their lengths
    opened = 0
    for item in sources:
        d = {"url": item} if isinstance(item, str) else dict(item)
        url, title = str(d.get("url") or ""), sanitize_text(d.get("title") or "", TITLE_MAX)
        gone = d.get("retracted") is True
        listed = {"found_by": tuple(x for x in d.get("found_by") or () if isinstance(x, Mapping))}
        try:
            url = check_url(url)
            if url in seen:
                continue
            seen[url] = url
            if d.get("lead_only") is True:
                about = f"; it is about {str(d['links_to'])[:500]}" if d.get("links_to") else ""
                states.append(SourceState(url, title, FOUND, f"LEAD_ONLY: a discussion is a lead and not evidence, so nothing is quoted from it{about}",
                                          kind="social", kind_reason="a discussion site", **listed))
                continue
            if gone:
                states.append(SourceState(url, title, FAILED, "RETRACTED: the work was withdrawn; nothing is taken from it", retracted=True, **listed))
                continue
            if normalize_url(url) in seen:
                states.append(SourceState(url, title, FAILED, f"SAME_PAGE: the same page as {seen[normalize_url(url)]}; one origin counts once", **listed))
                continue
            if opened >= limit:
                states.append(SourceState(url, title, FOUND, f"not opened: the limit of {limit} sources was reached", **listed))
                continue
            opened += 1
            page, name = _page(url, folder, web, today)
        except ReadError as exc:
            states.append(SourceState(url[:500], title, FAILED, str(exc), **listed))
            continue
        except OSError:                                      # the folder cannot be written: that is not the source's fault
            raise
        except Exception as exc:  # noqa: BLE001 - one odd page never costs the others
            states.append(SourceState(url[:500], title, FAILED, f"PAGE_NOT_READABLE: {type(exc).__name__}", **listed))
            continue
        if _RETRACTED.search(page["title"]) or _RETRACTED.search(title):
            states.append(SourceState(url, title or sanitize_text(page["title"], TITLE_MAX), FAILED, "RETRACTED: its title says that it was withdrawn; nothing is taken from it",
                                      retracted=True, **listed))
            continue
        addresses = {normalize_url(x) for x in (url, page["final_url"])}
        same = next((seen[x] for x in sorted(addresses) if x in seen), None)
        blocks = {b: len(b) for b in page["text"].split("\n\n")}
        main = normalize_url(page["canonical"]) if page["canonical"] else ""
        others = [x for x in dict.fromkeys([seen.get(main), claimed.get(main), *(claimed.get(x) for x in sorted(addresses))]) if x]
        same = same or next((x for x in others if _alike(blocks, texts[x])), None)
        if not same and others:                              # some sites name one main address for many articles
            page = {**page, "canonical": "", "notes": [*page["notes"], f"it shares a main address with {others[0]}, but its text is another one; both were kept"]}
        if same or page["text_sha256"] in seen:
            why = f"SAME_PAGE: the same page as {same}" if same else f"SAME_TEXT: identical to {seen[page['text_sha256']]}"
            states.append(SourceState(url, title, FAILED, f"{why}; one origin counts once", **listed))
            continue
        seen.update({x: url for x in (*addresses, page["text_sha256"])})
        texts[url] = blocks
        if main:
            claimed.setdefault(main, url)
        got, refused = find_statements(page["final_url"], page["text"], questions, topic=topic, language=page["numbers_language"])
        got = [_placed(s, page) for s in got]
        found += got
        states.append(replace(_described(url, title, d, page), state=READ if got else FETCHED, reason="" if got else "nothing in it matched the questions",
                              file=name, statements=len(got), left_out=page["hidden_parts"] + refused, **listed))
    answered = {i for s in found for i in s.questions}
    return Reading(sanitize_text(topic, TITLE_MAX), questions, tuple(states), tuple(found),
                   tuple(differences(found, origin=lambda s: site(s.url))), tuple(q for i, q in enumerate(questions) if i not in answered), web.requests,
                   web.retries)


_RETRACTED = re.compile(r"^\W*(?:(?:retracted|withdrawn|povučeno)(?: (?:article|paper|publication|study))?\s*[:\]]|retraction(?: note| notice)?(?: to)?\s*:|retraction (?:note|notice)\b|"
                        r"(?-i:RETRACTED)\b)|[\[(]retracted(?: (?:article|paper))?[\])]\W*$", re.I)


def _alike(a: Mapping[str, int], b: Mapping[str, int]) -> bool:
    """Whether the shorter text is nearly all in the other one."""
    return sum(n for x, n in a.items() if x in b) >= 0.8 * min(sum(a.values()), sum(b.values()))


def _placed(s: Statement, page: Mapping) -> Statement:
    """The statement with the page of the PDF or the part of the article it stands on, and whether it looks cut."""
    if page["content_type"] == PDF:
        s = replace(s, cut=not re.match(r"[\"'“„«(\[]*[^\W\d_a-zčćžšđäöüß]", s.quote) or not re.search(r"[.!?…:][\"'”’»)\]]*$", s.quote))
    here = [x for x in page["parts"] if x[0] <= s.start][-1:] if len(page["parts"]) > 1 or page["content_type"] == PDF else []
    return replace(s, page=here[0][1], part_url=here[0][2]) if here else s


def _described(url: str, title: str, listed: Mapping, page: Mapping) -> SourceState:
    """Who, when and what kind. What the page does not state is taken from the index that found it, and `came_from` says so."""
    origin = dict(page["came_from"])
    index = "the index that found it"

    def value(name, empty, given):
        if not page[name] and given:
            origin[name] = index
        return page[name] or given or empty
    names = listed.get("authors")
    authors = tuple(sanitize_text(a, AUTHOR_MAX) for a in value("authors", (), [a for a in names if isinstance(a, str)][:20] if isinstance(names, (list, tuple)) else ()))
    given = listed.get("published")
    try:
        given = given if isinstance(given, str) and parse_partial_date(given) else None
    except ValueError:
        given = None
    kind, reason = source_kind(url, page["final_url"], declared=listed.get("declared_type"), page_type=page["page_type"], journal=sanitize_text(page["journal"], PUBLISHER_MAX),
                               channels={str(x.get("channel")) for x in listed.get("found_by") or () if isinstance(x, Mapping)})
    own, notes = sanitize_text(page["title"], TITLE_MAX), list(page["notes"])
    if not page["published"] and not given and isinstance(listed.get("seen_on"), str):
        notes.append(f"the news index saw it on {listed['seen_on'][:10]}; when it was published is not stated")
    return SourceState(url, (title or own) if page["content_type"] == PDF else (own or title),        # the title inside a PDF is often a file name
                       FETCHED, final_url=page["final_url"], language=page["language"], published=value("published", None, given),
                       retrieved_on=page["retrieved_on"], text_sha256=page["text_sha256"], kind=kind, kind_reason=reason, authors=authors,
                       publisher=sanitize_text(value("publisher", "", listed.get("publisher")), PUBLISHER_MAX), modified=page["modified"],
                       canonical=page["canonical"], came_from=origin, notes=tuple(notes), content_type=page["content_type"])


def _main_address(stated: str, final_url: str) -> tuple[str, str]:
    """(the main address a page names, or "", a note when it was not used). Only https on the same site counts: another site
    could otherwise pass itself off as this one, or the other way round."""
    if not stated:
        return "", ""
    try:
        address = check_url(stated)
    except ReadError:
        return "", f"the page names a main address that is not a plain https address; not used: {sanitize_text(stated, 200)}"
    if site(address) != site(final_url):
        return "", f"the page names a main address on another site; not used: {address[:200]}"
    if urlsplit(address).path == "/" and not urlsplit(address).query and normalize_url(final_url) != normalize_url(address):
        return "", "the page names the front page of its site as its main address; not used"
    return address, ""


# not "p": in WordPress ?p=2 is the post with that number
_MARKED = re.compile(r"(?:/(?:page|stranica|seite)[/-]?|[?&](?:page|pg|paged|stranica|str|seite)=)(\d{1,3})(?=/?$|&)", re.I)
_BARE = re.compile(r"/(\d{1,3})/?$")


def _continues(first: str, link: str, number: int) -> bool:
    """Whether `link` is the first address plus "page `number`". Many sites use rel=next for the next article instead."""
    a, b = urlsplit(first), urlsplit(link)
    if a.hostname != b.hostname:
        return False
    a, b = (f"{x.path}?{x.query}".rstrip("?") for x in (a, b))
    base = _MARKED.sub("", a) if (m := _MARKED.search(a)) and m[1] == "1" else a
    for pattern in (_MARKED, _BARE):
        m = pattern.search(b)
        if m and int(m[1]) == number and pattern.sub("", b).rstrip("/") == base.rstrip("/") and base.strip("/"):
            return True
    return False


def _fetch(url: str, web: Web, today: dt.date) -> dict:
    """The page, and up to four more parts when the article goes on at further addresses. `complete` is False when a part is
    missing for a reason that may pass."""
    got = web.page(url)
    text = extract(got)
    canonical, note = _main_address(text.canonical, got.final_url)
    notes, complete, whole = [*text.notes, *([note] if note else [])], True, text.text
    parts = [[at, number, got.final_url] for at, number in text.pages] or [[0, 1, got.final_url]]
    origin = dict(text.came_from)
    if canonical:
        origin["canonical"] = "link rel=canonical"
    blocks, link, number = set(whole.split("\n\n")), text.next_page, 1
    while link:
        number += 1
        if not _continues(got.final_url, link, number):
            notes.append("the page names a next page that is not clearly a part of the same article; not read")
            break
        if number > MAX_PARTS:
            notes.append(f"only the first {MAX_PARTS} parts of the article were read; it goes on")
            break
        try:
            page = web.page(link)
            if not _continues(got.final_url, page.final_url, number) or page.content_type == PDF:
                raise ReadError("OTHER_PAGE", "the address leads to another page")
            more = extract(page)
        except Exception as exc:  # noqa: BLE001 - whatever is wrong with a part, the parts before it are good
            known = isinstance(exc, ReadError)
            notes.append(f"part {number} of the article could not be read ({exc if known else type(exc).__name__}); there may be more")
            complete = not (known and exc.code in _TEMPORARY)
            break
        new = [b for b in more.text.split("\n\n") if b not in blocks]         # what every part repeats is kept once
        if not new:
            break
        parts.append([len(whole) + 2, number, page.final_url])
        whole += "\n\n" + "\n\n".join(new)
        blocks.update(new)
        link = more.next_page
    if not text.language and text.detected:
        origin["language"] = "detected by counting small words; the page does not say"
    if text.journal and not text.publisher:
        origin["publisher"] = f"{origin['journal']} (the journal)"
    contradiction = not agree(text.language, text.detected)
    return {"schema": PAGE_SCHEMA, "requested_url": url, "final_url": got.final_url, "retrieved_on": today.isoformat(),
            "content_type": got.content_type, "body_sha256": hashlib.sha256(got.body).hexdigest(), "title": text.title,
            "language": text.language or text.detected, "numbers_language": "" if contradiction else text.language,        # "1,000" is only read when sure
            "published": text.published, "modified": text.modified, "authors": list(text.authors), "publisher": text.publisher or text.journal,
            "journal": text.journal, "page_type": text.page_type, "canonical": canonical, "came_from": origin, "notes": notes, "parts": parts,
            "complete": complete, "hidden_parts": text.hidden_parts, "text_sha256": hashlib.sha256(whole.encode("utf-8")).hexdigest(), "text": whole}


def _page(url: str, folder: Path, web: Web, today: dt.date) -> tuple[dict, str]:
    name = f"page-{hashlib.sha256(url.encode('utf-8')).hexdigest()[:20]}.json"
    stored = load_page(folder / name)
    if stored is not None and stored["requested_url"] != url:
        stored = None
    if stored is not None and stored["complete"]:
        return stored, name
    try:
        page = _fetch(url, web, today)
    except ReadError:
        if stored is not None:                              # what was read before is better than nothing
            return stored, name
        raise
    if stored is not None and not page["complete"] and len(page["text"]) < len(stored["text"]):
        return stored, name
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(page, f, ensure_ascii=False, indent=1)
        os.replace(tmp, folder / name)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return page, name


def page_problem(path: str | os.PathLike) -> str:
    """Why `load_page` gives nothing."""
    try:
        old = json.loads(Path(path).read_text(encoding="utf-8")).get("schema")
    except (OSError, ValueError, AttributeError, RecursionError):
        old = None
    return "the page was stored in an old format by an earlier version; read the source again" if isinstance(old, str) and old != PAGE_SCHEMA else \
        "the stored page is missing, damaged or was changed"


def load_page(path: str | os.PathLike) -> dict | None:
    """A stored page, or None when it is missing, damaged or was changed afterwards."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        texts = ("requested_url", "final_url", "retrieved_on", "title", "language", "text", "text_sha256", "numbers_language", "publisher", "journal",
                 "page_type", "canonical", "content_type")
        if d["schema"] == PAGE_SCHEMA and all(isinstance(d[k], str) for k in texts) and type(d["hidden_parts"]) is int \
                and all(isinstance(d[k], (str, type(None))) for k in ("published", "modified")) and type(d["complete"]) is bool \
                and all(isinstance(x, str) for x in (*d["authors"], *d["notes"], *d["came_from"].values())) \
                and d["parts"] and all(type(a) is int and type(n) is int and isinstance(u, str) for a, n, u in d["parts"]) \
                and hashlib.sha256(d["text"].encode("utf-8")).hexdigest() == d["text_sha256"]:
            return d
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    return None


def place(s: Statement | Mapping) -> str:
    """"page 3, " for a statement from a PDF or a part of an article, else ""."""
    page = s.get("page") if isinstance(s, Mapping) else s.page
    return f"page {page}, " if page else ""


def to_packet(reading: Reading, *, audience: str = "", language: str = "hr", topic_kind: TopicKind = TopicKind.SCIENCE,
              today: dt.date | None = None) -> dict:
    """The packet for `creative_director.ResearchContext.from_packet`. Every fact in it is a quote with its page and stays
    "unverified": this program found the words, nobody has judged them."""
    today = today or dt.date.today()
    agent = ResearchAgent(ProviderRegistry(), CreatorInterests(), clock=lambda: today)
    key = hashlib.sha256(json.dumps([reading.topic, reading.questions, [s.id for s in reading.statements]]).encode()).hexdigest()[:12]
    b = BriefBuilder(f"reading-{key}", reading.topic or (reading.questions or ("",))[0], AudienceProfile(sanitize_text(audience, NOTE_MAX) or "not specified", language=language),
                     agent, BriefType.ON_DEMAND, topic_kind)
    ids: dict[str, str] = {}
    for s in reading.sources:
        if s.state == READ:
            source: Source = make_source(s.final_url, s.title or site(s.final_url), dt.date.fromisoformat(s.retrieved_on),
                                         id="src-" + hashlib.sha256(s.final_url.encode()).hexdigest()[:12],
                                         published=s.published if s.published and s.published <= s.retrieved_on else None, language=s.language,
                                         publisher=s.publisher, authors=list(s.authors))
            ids[s.final_url] = b.add_source(source)
    names = {}
    for s in reading.statements:
        names[s.id] = f"{site(s.url)} ({s.id})"
        text = sanitize_text(s.quote, 1000)
        b.add_claim(s.id, text, ClaimKind.FACT, cites=[b.cite(ids[s.url], locator=f"{place(s)}characters {s.start}-{s.end} of the stored text", note="quote found by a program; not reviewed")],
                    caveats=(["the source itself words this carefully"] if s.careful else []) +
                    (["a page or column break may have cut this sentence"] if s.cut else []) +
                    ([] if text == s.quote else ["shortened or changed for safety; the exact words are in the stored page"]))
    for d in reading.differences:
        b.add_uncertainty(Uncertainty(f"Sources differ ({d.what}): {names[d.first]} and {names[d.second]}. {d.note}", UncertaintyKind.DISAGREEMENT, [d.first, d.second]))
    for q in reading.unanswered:
        b.add_uncertainty(Uncertainty(f"Open question, no source that was read had a matching statement: {q}"))
    unread = [s for s in reading.sources if s.state in (FOUND, FAILED)]
    b.add_uncertainty(Uncertainty(f"{sum(s.state == READ for s in reading.sources)} source(s) were read by a program that matches words; {len(unread)} could not be or were "
                                  "not opened. Every quote needs a person to judge it before it is stated as true.", UncertaintyKind.LIMITATION))
    brief, _ = b.build()
    brief.relevance = None
    packet = to_creative_director_packet(brief, agent.today(), agent.trust)
    if not audience:
        packet["audience"]["description"] = ""
    return packet
