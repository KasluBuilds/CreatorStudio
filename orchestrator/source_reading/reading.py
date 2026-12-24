"""Reading a list of sources: every one ends in a stated condition, and everything taken from it can be looked up again."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from research.agent import BriefBuilder, ResearchAgent
from research.models import AudienceProfile, BriefType, ClaimKind, Source, TopicKind, Uncertainty, UncertaintyKind
from research.outputs import to_creative_director_packet
from research.providers import ProviderRegistry
from research.safety import NOTE_MAX, TITLE_MAX, sanitize_text
from research.scoring import CreatorInterests
from research.sources import make_source

from .extract import extract
from .statements import Difference, Statement, differences, find_statements, stems
from .web import ReadError, Web, check_url

PAGE_SCHEMA = "source_reading.page/1"
RESULT_SCHEMA = "source_reading.result/1"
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
    left_out: int = 0                      # hidden parts and sentences written for software, not for a reader
    retracted: bool = False


@dataclass(frozen=True)
class Reading:
    topic: str
    questions: tuple[str, ...]
    sources: tuple[SourceState, ...]
    statements: tuple[Statement, ...]
    differences: tuple[Difference, ...]
    unanswered: tuple[str, ...]            # questions for which no source had a matching statement
    requests: int = 0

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
    seen: dict[str, str] = {}
    opened = 0
    for item in sources:
        d = {"url": item} if isinstance(item, str) else dict(item)
        url, title = str(d.get("url") or ""), sanitize_text(d.get("title") or "", TITLE_MAX)
        gone = d.get("retracted") is True
        try:
            url = check_url(url)
            if url in seen:
                continue
            seen[url] = url
            if gone:
                states.append(SourceState(url, title, FAILED, "RETRACTED: the work was withdrawn; nothing is taken from it", retracted=True))
                continue
            if opened >= limit:
                states.append(SourceState(url, title, FOUND, f"not opened: the limit of {limit} sources was reached"))
                continue
            opened += 1
            page, name = _page(url, folder, web, today)
        except ReadError as exc:
            states.append(SourceState(url[:500], title, FAILED, str(exc)))
            continue
        except OSError:                                      # the folder cannot be written: that is not the source's fault
            raise
        except Exception as exc:  # noqa: BLE001 - one odd page never costs the others
            states.append(SourceState(url[:500], title, FAILED, f"PAGE_NOT_READABLE: {type(exc).__name__}"))
            continue
        if page["text_sha256"] in seen:
            states.append(SourceState(url, title, FAILED, f"SAME_TEXT: identical to {seen[page['text_sha256']]}; one origin counts once"))
            continue
        seen[page["text_sha256"]] = url
        got, refused = find_statements(page["final_url"], page["text"], questions, topic=topic, language=page["language"])
        found += got
        states.append(SourceState(url, sanitize_text(page["title"], TITLE_MAX) or title, READ if got else FETCHED,
                                  "" if got else "nothing in it matched the questions", page["final_url"], page["language"], page["published"],
                                  page["retrieved_on"], page["text_sha256"], name, len(got), page["hidden_parts"] + refused))
    answered = {i for s in found for i in s.questions}
    return Reading(sanitize_text(topic, TITLE_MAX), questions, tuple(states), tuple(found),
                   tuple(differences(found, origin=lambda s: _site(s.url))), tuple(q for i, q in enumerate(questions) if i not in answered), web.requests)


def _site(url: str) -> str:
    """Two pages of one site are one voice."""
    host = urlsplit(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


def _page(url: str, folder: Path, web: Web, today: dt.date) -> tuple[dict, str]:
    name = f"page-{hashlib.sha256(url.encode('utf-8')).hexdigest()[:20]}.json"
    stored = load_page(folder / name)
    if stored is not None and stored["requested_url"] == url:
        return stored, name
    got = web.page(url)
    text = extract(got)
    page = {"schema": PAGE_SCHEMA, "requested_url": url, "final_url": got.final_url, "retrieved_on": today.isoformat(),
            "content_type": got.content_type, "body_sha256": hashlib.sha256(got.body).hexdigest(), "title": text.title, "language": text.language,
            "published": text.published, "hidden_parts": text.hidden_parts,
            "text_sha256": hashlib.sha256(text.text.encode("utf-8")).hexdigest(), "text": text.text}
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


def load_page(path: str | os.PathLike) -> dict | None:
    """A stored page, or None when it is missing, damaged or was changed afterwards."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        texts = ("requested_url", "final_url", "retrieved_on", "title", "language", "text", "text_sha256")
        if d["schema"] == PAGE_SCHEMA and all(isinstance(d[k], str) for k in texts) and type(d["hidden_parts"]) is int \
                and isinstance(d["published"], (str, type(None))) \
                and hashlib.sha256(d["text"].encode("utf-8")).hexdigest() == d["text_sha256"]:
            return d
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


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
            source: Source = make_source(s.final_url, s.title or _site(s.final_url), dt.date.fromisoformat(s.retrieved_on),
                                         id="src-" + hashlib.sha256(s.final_url.encode()).hexdigest()[:12],
                                         published=s.published if s.published and s.published <= s.retrieved_on else None, language=s.language)
            ids[s.final_url] = b.add_source(source)
    names = {}
    for s in reading.statements:
        names[s.id] = f"{_site(s.url)} ({s.id})"
        text = sanitize_text(s.quote, 1000)
        b.add_claim(s.id, text, ClaimKind.FACT, cites=[b.cite(ids[s.url], locator=f"characters {s.start}-{s.end} of the stored text", note="quote found by a program; not reviewed")],
                    caveats=(["the source itself words this carefully"] if s.careful else []) +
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
