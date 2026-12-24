"""Live research providers for the `research` package, and a builder for a Creative Director packet.

Sources: Wikipedia (hr, en), Crossref, Europe PMC and arXiv. Everything found is an unread LEAD: this package
fetches metadata, never reads a source, never writes a claim and never marks anything verified. See README.md.
"""
from .client import ALLOWED_HOSTS, USER_AGENT, Client, FetchError, Response, ResponseCache, Transport, UrllibTransport
from .packet import Budget, InputRejected, ResearchReport, build_packet, search_topic
from .providers import (ArxivProvider, CrossrefProvider, EuropePmcProvider, QueryRejected, WikipediaProvider,
                        default_providers, query_words)

__all__ = ["ALLOWED_HOSTS", "USER_AGENT", "ArxivProvider", "Budget", "Client", "CrossrefProvider",
           "EuropePmcProvider", "FetchError", "InputRejected", "QueryRejected", "ResearchReport", "Response",
           "ResponseCache", "Transport", "UrllibTransport", "WikipediaProvider", "build_packet",
           "default_providers", "query_words", "search_topic"]
