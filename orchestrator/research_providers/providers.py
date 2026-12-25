"""Search providers over free, keyless, official APIs. Each implements `research.ResearchProvider`.

A provider turns one query into `RawHit`s and invents nothing: a field the source does not state stays empty. The
`research` package then validates, sanitises and classifies every record; its text is data and is never interpreted.
What `RawHit` has no field for (last edit of a wiki page, retraction flag, true retrieval day) is kept in `facts`.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Any, Optional
from urllib.parse import quote, urlencode, urlsplit

from research.discovery import DiscoveryRequest, TopicCandidate
from research.models import SourceType, TopicKind
from research.providers import RawHit, SearchQuery
from research.safety import PLACEHOLDER, sanitize_text
from research.sources import make_source, normalize_doi, parse_partial_date, stable_source_id, url_problems

from .client import Client, FetchError

MAX_WORDS = 12
MAX_ROWS = 20
WIKI_LANGUAGES = ("hr", "en")

_SECRET_LABEL = (r"(?:(?:api|access|secret|private|licen[cs]e|product|encryption|ssh|wi-?fi)[ _-]?key|passcode|pin|"
                 r"lozink[aeu]|zapork[aeu]|[šs]ifr[aeu])")
_PRIVATE = [re.compile(p, re.I) for p in (
    r"\S@\S", r"://|\bwww\.",
    r"\\|\b[a-z]:/|(?:^|\s)~?/\w|\w/[^\s/]+/|\w/(?:\s|$)",                    # C:\x, d:/x, /x, a/b/c, a/  (not TCP/IP)
    r"\w{2}\.[a-z][a-z0-9]{1,5}\b",                                          # name.ext and host.tld alike
    r"\w\.(?:mp4|mov|mkv|avi|mxf|wav|mp3|m4a|srt|vtt|braw|r3d|json|txt|csv|docx?|xlsx?|pdf|png|jpe?g|heic|7z|zip|drp)\b",
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b", rf"\b{_SECRET_LABEL}\s*(?:[:=]|(?:is|je)\b)")]
# Ordinary words that the secret redactor would take for a label: "Mushroom key: species", "enzyme secretion: laccase".
_HARMLESS = re.compile(r"(?<![\w.\-])(?:key(?=\s*:\s+[^\W\d_]+(?:[\s,;.?!)]|$))|secret[eio][^\W\d_]*(?![\w.\-]))", re.I)
_WORD = re.compile(r"\w+(?:[-'’.]\w+)*")
_STOP = frozenset((
    "a an the and or of in on for to with by from at as is are was were be do does did can could should would will "
    "i you it its this that these those what how why when where who which "
    "i ili u na za od do s sa po o iz se je su li da ne kod pri što sto šta kako zašto zasto kada kad gdje tko koji "
    "koja koje koliko može moze mogu treba ovo to").split())


class QueryRejected(ValueError):
    """The text must not or cannot be sent to a public service. `code` says why; the text is never echoed."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def utf8(text: str) -> str:
    """`text` with lone surrogates replaced: JSON can carry them, but they cannot be written or sent."""
    return text.encode("utf-8", "replace").decode("utf-8")


def topic_words(text: object) -> tuple[list[str], bool]:
    """(all words of `text`, whether any of them says something). Lower case, so AND / OR / NOT are no operators."""
    if not isinstance(text, str):
        raise QueryRejected("QUERY_INVALID", "query must be text")
    text = "".join(c for c in unicodedata.normalize("NFC", utf8(text)) if unicodedata.category(c) != "Cf")
    probe = unicodedata.normalize("NFKC", text)
    redacted = PLACEHOLDER in sanitize_text(_HARMLESS.sub("word", probe), 10 ** 9)
    if redacted or any(p.search(probe) for p in _PRIVATE):
        raise QueryRejected("QUERY_PRIVATE", "query looks like it holds an e-mail, web address, path, file name or secret")
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        raise QueryRejected("QUERY_EMPTY", "query has no words")
    telling = [w for w in words if w not in _STOP]
    return telling or words, bool(telling)


def query_words(text: object) -> list[str]:
    """The topic words of `text`: the only thing that ever leaves this machine. Punctuation goes (so no search
    operator survives), question words go, and text that looks like an address, a path, a file or a secret is refused."""
    return topic_words(text)[0][:MAX_WORDS]


# ------------------------------------------------------------------ reading untrusted answers
def _str(value: Any) -> str:
    return utf8(value) if isinstance(value, str) else ""


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _first(value: Any) -> str:
    return _str(value[0]) if isinstance(value, list) and value else ""


_TAG = re.compile(r"</?(?:i|b|u|em|strong|sub|sup|span|sc|scp|small|br|p|(?:jats|mml):[\w-]+)(?:\s[^<>]{0,200})?/?>", re.I)


def _plain(value: Any) -> str:
    """Text without the inline markup (<i>, <span ...>) and entities these APIs put into titles. Markup is removed
    again after unescaping because Europe PMC was observed to send it as `&lt;i&gt;`. Other `<` signs are kept."""
    return _TAG.sub("", html.unescape(_TAG.sub("", _str(value)))).strip()


def _date(value: str) -> Optional[str]:
    """`value` if it is a real YYYY / YYYY-MM / YYYY-MM-DD date, else None (unknown). Precision is kept as stated."""
    try:
        return value if parse_partial_date(value) else None
    except ValueError:
        return None


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise FetchError("BAD_RESPONSE", "answer is not valid JSON") from None
    if not isinstance(data, dict):
        raise FetchError("BAD_RESPONSE", "answer is not a JSON object")
    return data


def _records(value: Any) -> list:
    if not isinstance(value, list):
        raise FetchError("BAD_RESPONSE", "answer has no result list")
    return value


def _xml(body: bytes) -> ET.Element:
    """Parse XML that has no DTD. Only UTF-8 is accepted, so a DOCTYPE cannot hide in another encoding, and with no
    DOCTYPE there are no entities to expand and nothing external to load."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FetchError("BAD_RESPONSE", "answer is not UTF-8") from None
    if re.search(r"<!\s*(?:doctype|entity)", text, re.I):
        raise FetchError("XML_DOCTYPE", "answer carries a DOCTYPE or an entity declaration")
    try:
        return ET.fromstring(text)
    except (ET.ParseError, ValueError, RecursionError):
        raise FetchError("BAD_RESPONSE", "answer is not valid XML") from None


# ------------------------------------------------------------------ providers
class _ApiProvider:
    name = ""
    accept = "application/json"
    channel = "index"                          # what kind of list it searches: index, reference, news, community, web
    hosts: frozenset[str] = frozenset()        # to be added to the client's allowlist; empty for the default providers

    def __init__(self, client: Client) -> None:
        self._client = client
        self.facts: dict[str, dict] = {}       # hit url -> {"doi", "last_edited", "retracted", "cached_on"}
        self.problem = ""                      # set by `_parse`: an answer that is usable but not whole

    def _sent(self, words: list[str]) -> list[str]:
        """The words this service is really asked for."""
        return words

    def _url(self, words: list[str], rows: int) -> str:
        raise NotImplementedError

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        raise NotImplementedError

    def search(self, query: SearchQuery) -> list[RawHit]:
        entry = {"provider": self.name, "words": "", "status": "failed", "hits": 0, "from_cache": False}
        self._client.searches.append(entry)
        words = self._sent(query_words(query.text))
        entry["words"] = " ".join(words)
        self.problem = ""
        rows = max(1, min(query.max_results, MAX_ROWS))
        got = self._client.fetch(self._url(words, rows), self._parse, accept=self.accept)
        pairs = got.value[:rows]
        for hit, extra in pairs:
            # The catalog keeps the first record of a source, so its facts stay; a retraction seen in any answer counts.
            known = self.facts.setdefault(hit.url, {"doi": normalize_doi(hit.doi), "cached_on": got.cached_on, **extra})
            known["retracted"] = bool(known.get("retracted") or extra.get("retracted"))
            by = {"provider": self.name, "channel": self.channel, "words": entry["words"]}
            if by not in known.setdefault("found_by", []):
                known["found_by"].append(by)
        entry.update(status="ok", hits=len(pairs), from_cache=got.cached_on is not None, problem=self.problem)
        return [hit for hit, _ in pairs]


class WikipediaProvider(_ApiProvider):
    """MediaWiki search on one language edition. A wiki page has no publication date; the API gives the last edit,
    which is recorded as exactly that and not as `published`."""
    channel = "reference"

    def __init__(self, client: Client, language: str) -> None:
        if language not in WIKI_LANGUAGES:
            raise ValueError(f"unsupported Wikipedia language (supported: {', '.join(WIKI_LANGUAGES)})")
        super().__init__(client)
        self.language, self.name = language, f"wikipedia-{language}"

    def _url(self, words: list[str], rows: int) -> str:
        return f"https://{self.language}.wikipedia.org/w/api.php?" + urlencode({
            "action": "query", "format": "json", "formatversion": 2, "list": "search", "srnamespace": 0,
            "srprop": "snippet|timestamp", "srlimit": rows, "srsearch": " ".join(words)})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        data = _json(body)
        if "error" in data:                    # MediaWiki reports errors with status 200
            code = re.sub(r"[^a-z0-9_-]", "", _str(_dict(data["error"]).get("code")).lower())[:40]
            raise FetchError("API_ERROR", f"MediaWiki error {code or 'unknown'}")
        out = []
        for item in map(_dict, _records(_dict(data.get("query")).get("search"))):
            title = _str(item.get("title"))
            url = (f"https://{self.language}.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="/:(),")
                   if title else "")
            out.append((RawHit(url, title, publisher="Wikipedia", language=self.language,
                               declared_type=SourceType.REFERENCE_WORK, snippet=_plain(item.get("snippet"))),
                        {"last_edited": _date(_str(item.get("timestamp"))[:10])}))
        return out

    def discover(self, request: DiscoveryRequest) -> list[TopicCandidate]:
        """Encyclopaedia topics related to `request.query` (a `research.DiscoveryProvider`). This is not a trend
        source: without a query it fails instead of returning an unexplained empty list."""
        if not request.query.strip():
            raise QueryRejected("QUERY_EMPTY", "Wikipedia discovery needs a topic; it does not know trends")
        today = request.as_of or dt.date.today()
        return [TopicCandidate(
            id=stable_source_id(h.url, prefix="T"), title=h.title, summary=h.snippet, category="",
            topic_kind=TopicKind.EVERGREEN, provider=self.name,
            lead_sources=[make_source(h.url, h.title, today, id=stable_source_id(h.url), publisher=h.publisher,
                                      language=h.language, declared_type=h.declared_type, provider=self.name)])
                for h in self.search(SearchQuery(request.query, "discover", max_results=request.max_candidates))
                if h.title]


# "journal-article" and "dataset" are not here: Crossref uses them for editorials, retraction notes and recommendation
# records too, so they do not state that something is primary research.
_CROSSREF_TYPES = {"reference-entry": SourceType.REFERENCE_WORK, "reference-book": SourceType.REFERENCE_WORK}


class CrossrefProvider(_ApiProvider):
    """Crossref works. The address is the DOI link. Crossref does not say whether a work was peer reviewed."""
    name = "crossref"

    def _url(self, words: list[str], rows: int) -> str:
        return "https://api.crossref.org/works?" + urlencode({
            "query.bibliographic": " ".join(words), "rows": rows,
            "select": "DOI,title,author,issued,type,publisher,relation,updated-by"})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        out = []
        for item in map(_dict, _records(_dict(_json(body).get("message")).get("items"))):
            doi = normalize_doi(_str(item.get("DOI")))
            kind = _CROSSREF_TYPES.get(_str(item.get("type")))
            people = map(_dict, _list(item.get("author")))
            authors = [" ".join(filter(None, (_str(a.get("given")), _str(a.get("family"))))) or _str(a.get("name"))
                       for a in people]
            article = next((normalize_doi(_str(r.get("id"))) for r in
                            map(_dict, _list(_dict(item.get("relation")).get("is-preprint-of")))
                            if r.get("id-type") == "doi"), "")
            if article:                        # "posted-content" alone does not say that something is a preprint
                kind = SourceType.PREPRINT
            retracted = any(u.get("type") in ("retraction", "removal", "withdrawal")
                            for u in map(_dict, _list(item.get("updated-by"))))
            out.append((RawHit(f"https://doi.org/{quote(doi, safe='/:;().,')}" if doi else "",
                               _plain(_first(item.get("title"))), publisher=_plain(item.get("publisher")),
                               authors=[a for a in map(_plain, authors) if a], published=self._issued(item),
                               declared_type=kind, doi=doi, version_of_doi=article), {"retracted": retracted}))
        return out

    @staticmethod
    def _issued(item: dict) -> Optional[str]:
        """Crossref dates have one to three parts; a missing month or day stays missing."""
        parts = _list(_dict(item.get("issued")).get("date-parts"))
        nums = _list(parts[0])[:3] if parts else []
        if not nums or not all(type(n) is int and 0 < n < 10000 for n in nums):
            return None
        return _date("-".join(f"{n:0{4 if i == 0 else 2}d}" for i, n in enumerate(nums)))


_NOT_PRIMARY = re.compile(r"review|meta-analysis|editorial|comment|letter|news|retraction|erratum|corrigendum|correction|"
                          r"concern|guideline|biograph|interview|lecture|address|historical|introductory|obituary")


class EuropePmcProvider(_ApiProvider):
    """Europe PMC: life-science articles and preprints, a good fit for biology and mycology."""
    name = "europepmc"

    def _url(self, words: list[str], rows: int) -> str:
        return "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urlencode({
            "query": " ".join(words), "format": "json", "resultType": "lite", "pageSize": rows})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        out = []
        for item in map(_dict, _records(_dict(_json(body).get("resultList")).get("result"))):
            db, ident = _str(item.get("source")), _str(item.get("id"))
            ok = re.fullmatch(r"[A-Z]{2,5}", db) and re.fullmatch(r"[A-Za-z0-9._/-]{1,60}", ident)
            kinds = _str(item.get("pubType")).lower()
            declared = (SourceType.PREPRINT if db == "PPR" or "preprint" in kinds else
                        # "journal article" accompanies reviews and editorials too, so it states nothing
                        SourceType.PRIMARY_RESEARCH if "research-article" in kinds and not _NOT_PRIMARY.search(kinds)
                        else None)
            out.append((RawHit(f"https://europepmc.org/article/{db}/{ident}" if ok else "", _plain(item.get("title")),
                               publisher=_plain(item.get("journalTitle")),
                               authors=[a for a in _plain(item.get("authorString")).rstrip(".").split(", ") if a],
                               published=_date(_str(item.get("firstPublicationDate"))) or _date(_str(item.get("pubYear"))),
                               declared_type=declared, doi=normalize_doi(_str(item.get("doi")))),
                        {"retracted": "retracted publication" in kinds}))
        return out


_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV_ID = re.compile(r"https?://arxiv\.org/abs/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7}))(?:v\d+)?")


class ArxivProvider(_ApiProvider):
    """arXiv preprints (Atom XML). `published` is the date of the first version."""
    name = "arxiv"
    accept = "application/atom+xml"

    def _url(self, words: list[str], rows: int) -> str:
        return "https://export.arxiv.org/api/query?" + urlencode({
            "search_query": " AND ".join(f'all:"{w}"' for w in words), "start": 0, "max_results": rows})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        root = _xml(body)
        if root.tag != f"{_ATOM}feed":
            raise FetchError("BAD_RESPONSE", "answer is not an Atom feed")
        out = []
        for e in root.findall(f"{_ATOM}entry"):
            link = (e.findtext(f"{_ATOM}id") or "").strip()
            if "/api/errors" in link:          # arXiv reports query errors as an entry
                raise FetchError("API_ERROR", "arXiv refused the query")
            m = _ARXIV_ID.fullmatch(link)
            article = normalize_doi(e.findtext("{http://arxiv.org/schemas/atom}doi") or "")
            out.append((RawHit(f"https://arxiv.org/abs/{m[1]}" if m else "", (e.findtext(f"{_ATOM}title") or "").strip(),
                               publisher="arXiv", declared_type=SourceType.PREPRINT,
                               authors=[a for a in ((x.findtext(f"{_ATOM}name") or "").strip()
                                                    for x in e.findall(f"{_ATOM}author")) if a],
                               published=_date((e.findtext(f"{_ATOM}published") or "").strip()[:10]),
                               snippet=(e.findtext(f"{_ATOM}summary") or "").strip(),
                               version_of_doi=article, work_id="" if article or not m else f"arxiv:{m[1]}"), {}))
        return out


_GDELT_LANGUAGES = {"English": "en", "Croatian": "hr", "German": "de"}


class GdeltNewsProvider(_ApiProvider):
    """News articles from the GDELT DOC 2.0 list (the last three months). GDELT states when it saw an article, not when
    it was published, so the day goes to `seen_on` and `published` stays unknown."""
    name, channel, hosts = "gdelt-news", "news", frozenset({"api.gdeltproject.org"})

    def _sent(self, words: list[str]) -> list[str]:
        words = [w for w in words if len(w) > 2]                                   # it refuses shorter words
        if not words:
            raise QueryRejected("QUERY_EMPTY", "GDELT needs a word of at least three letters")
        return words

    def _url(self, words: list[str], rows: int) -> str:
        words = [w if w.isalnum() else f'"{w}"' for w in words]
        return "https://api.gdeltproject.org/api/v2/doc/doc?" + urlencode({
            "query": " ".join(words), "mode": "ArtList", "format": "json", "maxrecords": rows, "sort": "HybridRel"})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        out = []
        for item in map(_dict, _records(gdelt_json(body).get("articles", []))):     # {} is its answer for "nothing"
            seen = re.match(r"(\d{4})(\d\d)(\d\d)T", _str(item.get("seendate")))
            out.append((RawHit(_str(item.get("url")), _plain(item.get("title")), publisher=_str(item.get("domain")),
                               language=_GDELT_LANGUAGES.get(_str(item.get("language")), "")),
                        {"seen_on": _date("-".join(seen.groups())) if seen else None}))
        return out


def gdelt_json(body: bytes) -> dict:
    """GDELT answers in plain text, with status 200, when it refuses a query or is asked too often."""
    if not body.lstrip().startswith((b"{", b"[")):
        if b"limit requests" in body[:300]:
            raise FetchError("RATE_LIMITED", "GDELT asks for fewer requests; try again later")
        raise FetchError("API_ERROR", "GDELT refused the query")
    return _json(body)


class HackerNewsProvider(_ApiProvider):
    """Discussions on Hacker News (Algolia index). The hit is the discussion, which is a lead and never evidence; the page
    it is about is recorded as `links_to`."""
    name, channel, hosts = "hackernews", "community", frozenset({"hn.algolia.com"})

    def _url(self, words: list[str], rows: int) -> str:
        return "https://hn.algolia.com/api/v1/search?" + urlencode({"query": " ".join(words), "tags": "story", "hitsPerPage": rows})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        out = []
        for item in map(_dict, _records(_json(body).get("hits"))):
            number, link = _str(item.get("objectID")), _str(item.get("url"))
            out.append((RawHit(f"https://news.ycombinator.com/item?id={number}" if number.isascii() and number.isdigit() else "",
                               _plain(item.get("title")), publisher="Hacker News", authors=[a for a in [_str(item.get("author"))] if a],
                               published=_date(_str(item.get("created_at"))[:10]), declared_type=SourceType.SOCIAL_COMMUNITY),
                        {"links_to": "" if not link or url_problems(link) else link}))
        return out


class SearxngProvider(_ApiProvider):
    """General web search through a SearXNG instance that the user runs or may use. There is no default address. The
    instance must allow the JSON format (many public ones refuse it)."""
    name, channel = "searxng", "web"

    def __init__(self, client: Client, address: str) -> None:
        self._base = searxng_address(address)
        super().__init__(client)

    def _url(self, words: list[str], rows: int) -> str:
        return f"{self._base}/search?" + urlencode({"q": " ".join(words), "format": "json"})

    def _parse(self, body: bytes) -> list[tuple[RawHit, dict]]:
        data = _json(body)
        rows = _records(data.get("results"))
        silent = len(_list(data.get("unresponsive_engines")))
        if silent and not rows:
            raise FetchError("UNAVAILABLE", "no result, and at least one search engine did not answer the instance")
        self.problem = f"{silent} search engine(s) did not answer the instance; there may be more results" if silent else ""
        return [(RawHit(_str(x.get("url")), _plain(x.get("title")), snippet=_plain(x.get("content")),
                        published=_date(_str(x.get("publishedDate"))[:10])), {}) for x in map(_dict, rows)]


def searxng_address(address: str) -> str:
    """The address without a slash at the end. ValueError when it is not a plain https address."""
    try:
        p = urlsplit(address.strip())
        plain = p.scheme == "https" and p.hostname and p.port in (None, 443) and p.username is None and p.password is None
    except (ValueError, AttributeError):
        plain = False
    if not plain or p.query or p.fragment:
        raise ValueError("the SearXNG address must look like https://search.example.org")
    return address.strip().rstrip("/")


EXTRA_PROVIDERS = {"news": GdeltNewsProvider, "community": HackerNewsProvider}


def default_providers(client: Client, languages: tuple[str, ...] = WIKI_LANGUAGES) -> list[_ApiProvider]:
    """The Wikipedia editions in `languages`, then the scholarly indexes (which are not split by language)."""
    return [*(WikipediaProvider(client, lang) for lang in languages),
            CrossrefProvider(client), EuropePmcProvider(client), ArxivProvider(client)]
