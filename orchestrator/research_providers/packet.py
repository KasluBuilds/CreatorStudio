"""Run the Research Agent over the live providers and hand the result to the Creative Director.

What comes out is deliberately modest. Metadata searches find leads; nobody has read them. So no claim is written:
that would mean inventing what a source says. The packet carries the open questions and says that nothing is
verified; the report carries the leads, every search, every rejected record and every failure.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import os
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import urlsplit

from research.agent import BriefBuilder, ResearchAgent
from research.models import AudienceProfile, BriefType, Source, TopicKind, Uncertainty, UncertaintyKind
from research.outputs import to_creative_director_packet
from research.providers import ProviderRegistry, ResearchBudget, SearchQuery
from research.safety import NOTE_MAX, TITLE_MAX, looks_like_instruction, sanitize_text
from research.scoring import CreatorInterests
from research.sources import parse_partial_date

from .client import Client, ResponseCache, Transport, UrllibTransport
from .providers import (EXTRA_PROVIDERS, MAX_WORDS, WIKI_LANGUAGES, QueryRejected, SearxngProvider, default_providers, searxng_address,
                        topic_words, utf8)


class InputRejected(ValueError):
    """The caller's topic or language cannot be used. `code` is stable. (A failed SOURCE never raises.)"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class Budget:
    """Limits of one run. One question costs one search per provider; a retry or redirect costs a request."""
    max_searches: int = 20
    max_requests: int = 25
    max_sources: int = 40
    results_per_search: int = 5
    max_seconds: float = 180.0


@dataclass(frozen=True)
class ResearchReport:
    """status: "ok"; "partial" (something failed or was cut short; there may even be no source); "empty" (every search
    worked and found nothing); "failed" (no source could be searched)."""
    status: str
    topic: str
    searches: tuple[dict, ...]
    searches_planned: int
    requests: int
    cache_hits: int
    budget_exhausted: bool
    sources: tuple[dict, ...]
    background_topics: tuple[dict, ...]
    open_questions: tuple[str, ...]
    rejected: tuple[dict, ...]
    failures: tuple[dict, ...]
    unverified: tuple[str, ...]
    queries: tuple[dict, ...] = ()       # what was searched: {"words", "origin": topic | question | form, "text"}

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def search_topic(topic: str, *, questions: Iterable[str] = (), transport: Optional[Transport] = None,
                 budget: Budget = Budget(), languages: tuple[str, ...] = WIKI_LANGUAGES,
                 cache_dir: Optional[str | os.PathLike] = None, forms: Iterable[str] = (), also: Iterable[str] = (),
                 searxng: Optional[str] = None) -> ResearchReport:
    """Search every provider and return the report only. Without a `transport` the real network is used. For `forms`,
    `also` and `searxng` see `build_packet`."""
    return _run(topic, questions, transport, budget, languages, cache_dir, forms, also, searxng)[0]


def build_packet(topic: str, *, questions: Iterable[str] = (), transport: Optional[Transport] = None,
                 budget: Budget = Budget(), languages: tuple[str, ...] = WIKI_LANGUAGES, audience: str = "",
                 topic_kind: TopicKind = TopicKind.SCIENCE,
                 cache_dir: Optional[str | os.PathLike] = None, forms: Iterable[str] = (), also: Iterable[str] = (),
                 searxng: Optional[str] = None) -> tuple[dict, ResearchReport]:
    """(packet for `creative_director.ResearchContext.from_packet`, report). A source that is down is listed in the
    report and in the packet; if all are down the packet is valid and says so. `topic_kind` is the caller's call:
    nothing here can classify a topic. Without a `transport` the real network is used.
    `forms`: other wordings to search as they are, such as the English or scientific name of a Croatian topic; the
    topic and questions stay as asked, and every source says which words found it. `also`: "news" (GDELT) and
    "community" (Hacker News, leads only). `searxng`: https address of the user's own web search; None = not used.
    Raises InputRejected only for an unusable topic, language, provider name or search address."""
    report, sources, agent = _run(topic, questions, transport, budget, languages, cache_dir, forms, also, searxng)
    brief_id = "research-" + hashlib.sha256(report.topic.encode("utf-8")).hexdigest()[:12]
    audience = sanitize_text(utf8(audience), NOTE_MAX)
    b = BriefBuilder(brief_id, report.topic, AudienceProfile(audience or "not specified", language=languages[0]), agent,
                     BriefType.ON_DEMAND, topic_kind)
    for s in sources:
        b.add_source(s)
    for text in dict.fromkeys(e["words"] for e in report.searches if e["words"]):
        b.add_query(text)
    for q in report.open_questions:
        b.add_uncertainty(Uncertainty(f"Open question, not answered by the automatic search: {q}"))
    for text in report.unverified:
        b.add_uncertainty(Uncertainty(text, UncertaintyKind.LIMITATION))
    brief, _ = b.build()
    brief.relevance = None           # a relevance score needs the creator's interests, which this package does not have
    packet = to_creative_director_packet(brief, agent.today(), agent.trust)
    if not audience:
        packet["audience"]["description"] = ""    # else the director would present the placeholder as an audience
    return packet, report


def _run(topic: str, questions: Iterable[str], transport: Optional[Transport], budget: Budget, languages: tuple[str, ...],
         cache_dir, forms: Iterable[str] = (), also: Iterable[str] = (), searxng: Optional[str] = None) -> tuple[ResearchReport, list[Source], ResearchAgent]:
    try:
        words, _ = topic_words(topic)
    except QueryRejected as e:
        raise InputRejected(e.code, "the topic cannot be used as a public search query") from None
    if not languages or any(lang not in WIKI_LANGUAGES for lang in languages):
        raise InputRejected("LANGUAGE_UNSUPPORTED", f"supported: {', '.join(WIKI_LANGUAGES)}")
    more = [EXTRA_PROVIDERS.get(x) for x in dict.fromkeys([also] if isinstance(also, str) else also)]
    if None in more:
        raise InputRejected("PROVIDER_UNKNOWN", f"supported: {', '.join(EXTRA_PROVIDERS)}")
    hosts = {h for p in more for h in p.hosts}
    if searxng is not None:
        try:
            hosts.add(urlsplit(searxng_address(searxng)).hostname)
        except ValueError as e:
            raise InputRejected("SEARCH_ADDRESS", str(e)) from None
    today = dt.date.today()
    client = Client(transport or UrllibTransport(), cache=ResponseCache(cache_dir) if cache_dir is not None else None,
                    max_requests=budget.max_requests, max_seconds=budget.max_seconds, extra_hosts=hosts)
    providers = [*default_providers(client, tuple(dict.fromkeys(languages))), *(p(client) for p in more),
                 *([SearxngProvider(client, searxng)] if searxng is not None else [])]
    registry = ProviderRegistry()
    for p in providers:
        registry.register_search(p)
    agent = ResearchAgent(registry, CreatorInterests(), clock=lambda: today)

    failures: list[dict] = []
    asked: list[str] = []
    if len(words) > MAX_WORDS:
        failures.append({"provider": "", "error": "QUERY_CUT",
                         "message": f"only the first {MAX_WORDS} words of the topic were searched"})
    queries = {" ".join(words[:MAX_WORDS]): ("topic", sanitize_text(utf8(topic), TITLE_MAX))}
    for q in [questions] if isinstance(questions, str) else questions:
        asked.append(sanitize_text(utf8(q) if isinstance(q, str) else "", NOTE_MAX))
        try:
            question, telling = topic_words(q)
            extra = [w for w in dict.fromkeys(question) if w not in words] if telling else []
            queries.setdefault(" ".join((words + extra)[:MAX_WORDS]), ("question", asked[-1]))
            if extra and len(words) + len(extra) > MAX_WORDS:
                failures.append({"provider": "", "error": "QUERY_CUT", "message":
                                 f"a question was not searched with all its words (limit {MAX_WORDS} with the topic)"})
        except QueryRejected as e:
            failures.append({"provider": "", "error": e.code, "message": "a question was not sent to any source"})
    for form in [forms] if isinstance(forms, str) else forms:
        try:
            said = topic_words(form)[0]
            queries.setdefault(" ".join(said[:MAX_WORDS]), ("form", sanitize_text(utf8(form), NOTE_MAX)))
            if len(said) > MAX_WORDS:
                failures.append({"provider": "", "error": "QUERY_CUT", "message": f"only the first {MAX_WORDS} words of a form were searched"})
        except QueryRejected as e:
            failures.append({"provider": "", "error": e.code, "message": "a form of the topic was not sent to any source"})

    spent = ResearchBudget(max_queries=budget.max_searches, max_sources=budget.max_sources)
    rejected: list[dict] = []
    exhausted = False
    for text in queries:
        got = agent.gather_sources(SearchQuery(text, max_results=budget.results_per_search), spent)
        failures += [{"provider": e.provider, "error": e.error_type, "message": e.message}
                     for e in got.errors if e.error_type != "QuarantinedRecord"]
        rejected += [{"provider": r.provider, "reasons": r.reasons, "host": r.host} for r in got.quarantined]
        if got.budget_exhausted:
            exhausted = True
            break

    failures += [{"provider": e["provider"], "error": "INCOMPLETE", "message": e["problem"]} for e in client.searches if e.get("problem")]
    sources = _apply_facts(agent.catalog.sources, providers, rejected)
    planned = len(queries) * len(providers)
    if not any(e["status"] == "ok" for e in client.searches):
        status = "failed"
    elif failures or exhausted or len(client.searches) < planned:
        status = "partial"
    else:
        status = "ok" if sources else "empty"
    failures += [{"provider": "cache", "error": "CacheError", "message": m} for m in dict.fromkeys(client.cache_problems)]
    report = ResearchReport(
        status=status, topic=sanitize_text(utf8(topic), TITLE_MAX), searches=tuple(client.searches),
        searches_planned=planned, requests=client.requests, cache_hits=client.cache_hits, budget_exhausted=exhausted,
        sources=tuple(_source_entry(s, providers) for s in sources),
        background_topics=tuple({"title": s.title, "language": s.language, "source_id": s.id}
                                for s in sources if s.provider.startswith("wikipedia-")),
        open_questions=tuple(q for q in asked if q), rejected=tuple(rejected), failures=tuple(failures),
        unverified=tuple(_unverified(status, len(sources), failures, exhausted)),
        queries=tuple({"words": w, "origin": origin, "text": text} for w, (origin, text) in queries.items()))
    return report, sources, agent


def _facts(s: Source, providers: list) -> list[dict]:
    """What the providers stated about this source, matched by address or DOI (two indexes can list one work)."""
    return [f for p in providers for url, f in p.facts.items() if url == s.url or (s.doi and f["doi"] == s.doi)]


def _apply_facts(sources: list[Source], providers: list, rejected: list[dict]) -> list[Source]:
    """Put the true retrieval day and any retraction on each source."""
    kept = []
    for s in sources:
        facts = _facts(s, providers)
        s.retracted = any(f.get("retracted") for f in facts)
        s.retrieved_at = min([s.retrieved_at, *(f["cached_on"] for f in facts if f["cached_on"])])
        published = parse_partial_date(s.published)
        if published and published[0] > s.retrieved_at:      # cached before its stated date: refused then as well
            rejected.append({"provider": s.provider, "reasons": ["PUBLISHED_AFTER_RETRIEVED"], "host": ""})
            continue
        kept.append(s)
    return kept


def _source_entry(s: Source, providers: list) -> dict:
    facts = _facts(s, providers)
    found_by = [by for f in facts for by in f["found_by"]]
    return {"id": s.id, "title": s.title, "url": s.url, "doi": s.doi, "publisher": s.publisher, "authors": list(s.authors),
            "published": s.published, "last_edited": next((f["last_edited"] for f in facts if f.get("last_edited")), None),
            "seen_on": next((f["seen_on"] for f in facts if f.get("seen_on")), None),        # by the news index
            "links_to": next((f["links_to"] for f in facts if f.get("links_to")), ""),        # the page a discussion is about
            "found_by": found_by, "lead_only": any(by["channel"] == "community" for by in found_by),
            "retrieved_on": s.retrieved_at.isoformat(), "language": s.language,
            "declared_type": s.declared_type.value if s.declared_type else None, "classified_type": s.source_type.value,
            "peer_reviewed": "unknown", "retracted": s.retracted, "providers": s.provider.split(","),
            "instruction_like_text": any(map(looks_like_instruction, (s.title, s.publisher, *s.authors))),
            "evidence_stage": "unread_lead"}


def _unverified(status: str, count: int, failures: list[dict], exhausted: bool) -> list[str]:
    out = ["No claim was written and nothing is verified: the automatic search collects metadata and does not read "
           f"sources. {count} source(s) are unread leads for a person to assess."]
    if status == "failed":
        out.append("No source could be searched, so this result says nothing about the topic.")
    elif not count:
        out.append("The searches returned no usable source. That is not evidence that none exists.")
    down = dict.fromkeys(f["provider"] for f in failures if f["provider"] and f["provider"] != "cache")
    out += [f"Incomplete search: {name} failed or was cut short for at least one query." for name in down]
    out += [f"Incomplete search: {m}." for m in dict.fromkeys(f["message"] for f in failures if not f["provider"])]
    if exhausted:
        out.append("Incomplete search: the budget of this run was used up.")
    return out
