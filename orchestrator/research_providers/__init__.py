"""Live research providers for the `research` package, and a builder for a Creative Director packet.

Sources: Wikipedia (hr, en), Crossref, Europe PMC and arXiv; on request also GDELT news, Hacker News and the user's own
SearXNG web search. Everything found is an unread LEAD: this package
fetches metadata, never reads a source, never writes a claim and never marks anything verified. See README.md.
"""
from .client import ALLOWED_HOSTS, USER_AGENT, Client, FetchError, Response, ResponseCache, Transport, UrllibTransport, retry_after
from .packet import Budget, InputRejected, ResearchReport, build_packet, search_topic
from .providers import (ArxivProvider, CrossrefProvider, EuropePmcProvider, GdeltNewsProvider, HackerNewsProvider, QueryRejected,
                        SearxngProvider, WikipediaProvider, default_providers, query_words)

__all__ = ["ALLOWED_HOSTS", "USER_AGENT", "ArxivProvider", "Budget", "Client", "CrossrefProvider",
           "EuropePmcProvider", "FetchError", "GdeltNewsProvider", "HackerNewsProvider", "InputRejected", "QueryRejected",
           "ResearchReport", "Response", "ResponseCache", "SearxngProvider", "Transport", "UrllibTransport", "WikipediaProvider",
           "build_packet", "default_providers", "query_words", "retry_after", "search_topic"]
