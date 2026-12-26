"""RSS 2.0, RSS 1.0 (RDF) and Atom into items of the contract. What a feed does not state stays "" or null, and what was wrong is counted."""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

from research.safety import AUTHOR_MAX, PUBLISHER_MAX, TITLE_MAX, sanitize_text
from research_providers import FetchError
from research_providers.providers import _xml
from source_reading.web import ReadError, check_url

SCHEMA = "topic_sources.item/1"
TYPES = ("application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/xml", "text/xml", "text/html", "text/plain")
SUMMARY_MAX, GUID_MAX = 500, 500
MAX_ITEMS = 200                     # of one feed; the rest is counted and left out
OLDEST = 1990                       # a feed entry cannot be older than feeds are; 1970 is an empty date field
_ATOM, _RSS1, _DC = "{http://www.w3.org/2005/Atom}", "{http://purl.org/rss/1.0/}", "{http://purl.org/dc/elements/1.1/}"
_RDF, _HT, _CONTENT = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}", "{https://trends.google.com/trending/rss}", "{http://purl.org/rss/1.0/modules/content/}"
_BASE = "{http://www.w3.org/XML/1998/namespace}base"
_ENCODINGS = {"iso-8859-1", "iso-8859-2", "windows-1250", "windows-1252"}
FIELD_MAX = 20_000                  # characters of one field that are looked at; hostile text must not cost time
_TAG = re.compile(r"</?(?:a|abbr|b|blockquote|br|code|div|em|figcaption|figure|h[1-6]|hr|i|iframe|img|li|ol|p|pre|script|small|span|strong|style|sub|sup|svg|"
                  r"table|td|th|tr|u|ul|video)\b[^<>]*>", re.I)
_ZONES = {"CET": 1, "CEST": 2}      # the ones Croatian sites write; the standard library does not know them
_TRACKING = re.compile(r"(?:utm_\w+|at_(?:medium|campaign|link\w*|custom\w*|format|ptr\w*|bbc\w*)|fbclid|gclid|dclid|yclid|msclkid|igshid|mc_[ce]id|_ga|cmp|ns_\w+)", re.I)


class FeedError(Exception):
    """An answer that is not a usable feed; `code` is stable."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}")


@dataclass
class Parsed:
    items: list[dict] = field(default_factory=list)
    problems: Counter = field(default_factory=Counter)     # what was left out or not understood, in words -> how many


# ------------------------------------------------------------------ single values
class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        if tag not in ("a", "b", "i", "em", "strong", "span", "sub", "sup", "small", "u"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style") and self.skip > 0
        if tag in ("p", "div", "li", "td", "h1", "h2", "h3", "h4"):
            self.out.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _short(text: str) -> str:
    """At most FIELD_MAX characters, not cut inside a tag."""
    if len(text) <= FIELD_MAX:
        return text
    text = text[:FIELD_MAX]
    return text[:text.rfind("<")] if text.rfind("<") > text.rfind(">") else text


def _without_footer(text: str) -> str:
    """WordPress ends every summary with "The post X appeared first on Y."."""
    at = text.rfind(" appeared first on ")
    start = text.rfind("The post ", 0, at) if at >= 0 and len(text) - at <= 120 else -1
    return text[:start] if start >= 0 and at - start <= 400 else text


def plain(text: str, limit: int) -> str:
    """Text without markup, bounded and cleaned, also when the markup was escaped twice."""
    text = _short(text)
    for _ in range(3):
        p = _Text()
        p.feed(text)
        p.close()
        text = "".join(p.out)
        if not _TAG.search(text):
            break
    return sanitize_text(_without_footer(" ".join(_TAG.sub(" ", text).split())), limit)


def utc(text: str, now: dt.datetime) -> tuple[str | None, str]:
    """(date in UTC or null, what is wrong with it). A time without a zone is not turned into one: nobody said which."""
    text = " ".join(text.split())
    if not text:
        return None, "without a date"
    if len(text) > 100:
        return None, "with an unreadable date"
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            day = dt.date.fromisoformat(text)
            when, out = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc), text
        else:
            if re.match(r"\d{4}-\d\d-\d\d[T ]", text):
                when = dt.datetime.fromisoformat(text)
            else:
                when = email.utils.parsedate_to_datetime(text)
                zone = text.rsplit(" ", 1)[-1]
                if when.tzinfo is None and (zone == "-0000" or zone.upper() in _ZONES):
                    when = when.replace(tzinfo=dt.timezone(dt.timedelta(hours=_ZONES.get(zone.upper(), 0))))
            if when.tzinfo is None:
                return None, "with a date without a time zone"
            when = when.astimezone(dt.timezone.utc)
            out = when.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError, IndexError):
        return None, "with an unreadable date"
    if when > now + dt.timedelta(days=1):
        return None, "with a date in the future"
    return (out, "") if when.year >= OLDEST else (None, "with an impossible date")


def clean_url(address: str, base: str) -> str:
    """The https address without fragment and tracking parameters, or "" when there is none that may be kept."""
    address = address.strip()
    if not address or len(address) > 4096:
        return ""
    try:
        p = urlsplit(urljoin(base, address))
        query = "&".join(x for x in p.query.split("&") if not _TRACKING.fullmatch(x.split("=", 1)[0]))
        return check_url(urlunsplit((p.scheme, p.netloc, p.path, query, "")))
    except (ValueError, ReadError):
        return ""


def item_id(source: str, key: str) -> str:
    return "i-" + hashlib.sha256((source + key).encode("utf-8", "replace")).hexdigest()[:16]


def make_item(source: dict, *, title: str, now: dt.datetime, feed: str, url: str = "", guid: str = "", address: str = "", **more) -> dict:
    """An item of the contract; `address` is the address as the source wrote it."""
    fragment = address.partition("#")[2]
    return {"schema": SCHEMA, "id": item_id(source["id"], url + (f"#{fragment}" if fragment else "") if url else guid or address or title), "source": source["id"], "kind": source["kind"], "title": title,
            "summary": "", "url": url, "publisher": sanitize_text(source["name"], PUBLISHER_MAX), "author": "", "language": source["language"],
            "region": source["region"], "category": source["category"], "published": None, "collected_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "signals": [], "references": [], "provenance": {"adapter": source["adapter"], "feed": feed, "guid": guid, "address": address}, **more}


def keys(item: dict) -> list[str]:
    """Two entries are the same thing when one of these is equal: the address with its fragment; the address without it and the
    title; the guid and the title. An address that is not kept (http only, or refused) counts only with the title and within its source. A guid that is an address counts in every source, another one only within its own. Address
    parts or guids alone do not decide: some feeds use one for many stories."""
    guid, address, title = item["provenance"]["guid"], item["provenance"]["address"], " ".join(item["title"].casefold().split())
    out = []
    if item["url"]:
        out += [f"u:{item['url']}#{address.partition('#')[2]}", f"t:{item['url']} {title}"]
    elif address:
        out.append(f"a:{item['source']}:{address} {title}")
    if guid:
        out.append("g:" + ("" if guid.startswith(("https://", "http://")) else item["source"] + ":") + f"{guid} {title}")
    return out or ["i:" + item["id"]]


# ------------------------------------------------------------------ the feed
def _text(el: ET.Element, *names: str) -> str:
    """The text of the first of these children that has one, bounded."""
    for name in names:
        for child in el.findall(name):
            text = "".join(child.itertext()).strip()
            if text:
                return _short(text)
    return ""


def _is_page(head: str) -> bool:
    while head.startswith("<!--") and (end := head.find("-->", 4)) >= 0:
        head = head[end + 3:].lstrip()
    return re.match(r"<(?:!doctype\s+html|html)\b", head) is not None


def _unquoted(body: bytes) -> bytes:
    """A web page quoted in a CDATA part may bring its own DOCTYPE. It is taken out, never skipped over: whatever is left is
    refused by `_xml`, so a text that only looks quoted gains nothing."""
    out, at = [], 0
    while (start := body.find(b"<![CDATA[", at)) >= 0 and (end := body.find(b"]]>", start)) >= 0:
        out += [body[at:start], re.sub(rb"<!\s*doctype[^<>]*>", b"", body[start:end], flags=re.I)]
        at = end
    return b"".join([*out, body[at:]])


def _root(body: bytes, charset: str | None) -> ET.Element:
    head = body[:500].decode("latin-1").lstrip("ï»¿ \t\r\n").lower()
    if _is_page(head):
        raise FeedError("HTML_NOT_FEED", "the address answered with a web page instead of a feed")
    if not body.strip():
        raise FeedError("EMPTY_ANSWER", "the answer has no content")
    declared = re.match(r"<\?xml[^>]*?encoding=[\"']([\w.\-]+)", head)
    encoding = (charset or (declared.group(1) if declared else "")).lower()
    if encoding in _ENCODINGS:
        body = body.decode(encoding, "replace").encode("utf-8")
    try:
        return _xml(_unquoted(body))
    except FetchError as exc:
        raise FeedError("XML_DOCTYPE" if exc.code == "XML_DOCTYPE" else "MALFORMED", exc.message) from None


def _entries(root: ET.Element) -> tuple[ET.Element, list[ET.Element]]:
    """(the element that describes the feed, its entries)"""
    if root.tag == "rss" and root.find("channel") is not None:
        return root.find("channel"), root.findall("channel/item")
    if root.tag == _RDF + "RDF":
        channel = root.find(_RSS1 + "channel")
        return (root if channel is None else channel), root.findall(_RSS1 + "item")
    if root.tag == _ATOM + "feed":
        return root, root.findall(_ATOM + "entry")
    raise FeedError("NOT_A_FEED", "XML, but neither RSS nor Atom")


def _base(el: ET.Element) -> str:
    base = el.get(_BASE) or ""
    return base if len(base) < 2048 else ""


def _link(el: ET.Element) -> str:
    links = [x for x in el.findall(_ATOM + "link") if x.get("rel", "alternate") == "alternate" and x.get("href")]
    if el.tag.startswith(_ATOM):
        return next((x.get("href") for x in links if x.get("type", "text/html") == "text/html"), links[0].get("href") if links else "")
    guid = el.find("guid")
    permalink = _text(el, "guid") if guid is not None and guid.get("isPermaLink", "true") == "true" else ""
    return _text(el, "link", _RSS1 + "link") or (permalink if permalink.startswith("https://") else "")


def _author(el: ET.Element) -> str:
    """A name; an e-mail address is left out."""
    text = _text(el, _DC + "creator", f"{_ATOM}author/{_ATOM}name", "author")
    if "@" in text:
        inside = re.search(r"\(([^()@]+)\)", text)
        text = inside.group(1) if inside else ""
    return plain(text, AUTHOR_MAX)


def traffic(text: str) -> int | None:
    """"200+", "2K+", "10,000+" as a number."""
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+|\d{1,12}(?:\.\d+)?)\s*([KM]?)\+?", text.strip(), re.I) if len(text) <= 20 else None
    if not m:
        return None
    number, unit = m.groups()
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", number):
        number = re.sub(r"[.,]", "", number)
    return round(float(number) * {"": 1, "K": 1000, "M": 1_000_000}[unit.upper()])


def _trend(el: ET.Element, source: dict, base: str, out: Parsed) -> dict:
    """What Google's list adds to an entry: how much it was searched, and the news it shows beside it."""
    stated, more = _text(el, _HT + "approx_traffic"), {}
    count = traffic(stated)
    if count is None:
        out.problems["without a readable number of searches"] += 1
    else:
        more["signals"] = [{"name": "search_traffic", "value": count, "at_least": stated.rstrip().endswith("+"), "unit": "searches",
                            "counted": sanitize_text(f'approximate number of Google searches in {source["region"] or "the region of the list"}, the list says "{stated}"', 200),
                            "counted_by": "Google Trends", "day": None}]
    news = el.findall(_HT + "news_item")[:20]
    said = [(plain(_text(n, _HT + "news_item_title"), TITLE_MAX), plain(_text(n, _HT + "news_item_source"), PUBLISHER_MAX)) for n in news]
    more["summary"] = sanitize_text("; ".join(t + (f" ({s})" if s else "") for t, s in said if t), SUMMARY_MAX)
    more["references"] = list(dict.fromkeys(u for u in (clean_url(_text(n, _HT + "news_item_url"), base) for n in news) if u))
    return more


def parse_feed(body: bytes, source: dict, *, feed_url: str, now: dt.datetime, charset: str | None = None) -> Parsed:
    """All entries of one feed, each thing once. FeedError when the answer is no feed."""
    root = _root(body, charset)
    channel, entries = _entries(root)
    home = _text(channel, "link", _RSS1 + "link")
    base = urljoin(feed_url, _base(root) or _base(channel) or (home if home.startswith("https://") and len(home) < 2048 else ""))
    own = {clean_url(feed_url, feed_url), clean_url(home, feed_url)}         # the address of the feed or its front page names no entry
    language = _text(channel, "language", _DC + "language").lower()[:2]
    if not source["language"] and language in ("hr", "en"):
        source = {**source, "language": language}
    out, seen = Parsed(), set()
    if len(entries) > MAX_ITEMS:
        out.problems[f"left out, more than {MAX_ITEMS} in the feed"] = len(entries) - MAX_ITEMS
    for el in entries[:MAX_ITEMS]:
        node = el.find(_ATOM + "title")
        raw = _text(el, "title", _RSS1 + "title", _ATOM + "title", _DC + "title")
        title = sanitize_text(raw, TITLE_MAX) if node is not None and node.get("type", "text") == "text" else plain(raw, TITLE_MAX)
        if not title:
            out.problems["left out, without a title"] += 1
            continue
        address = _link(el)
        url = clean_url(address, urljoin(base, _base(el)))
        if url in own and "#" not in address:
            url = address = ""
        guid = sanitize_text(_text(el, "guid", _ATOM + "id") or _short(el.get(_RDF + "about") or ""), GUID_MAX)
        trend = source["adapter"] == "google_trends"
        if trend:
            url, address, guid = "", "", guid or title.casefold()            # the same words on another day are the same subject
        published, wrong = utc(_text(el, "pubDate", _DC + "date", _ATOM + "published"), now)
        more = {"summary": plain(_text(el, "description", _RSS1 + "description", _ATOM + "summary", _CONTENT + "encoded", _ATOM + "content"), SUMMARY_MAX),
                "author": _author(el), "published": published}
        origin = el.find("source")
        if origin is not None and origin.get("url") and (origin.text or "").strip():
            more["publisher"] = plain(origin.text, PUBLISHER_MAX)            # a feed that passes on the work of others names them
        if not source["category"]:
            more["category"] = plain(_text(el, "category", _DC + "subject"), PUBLISHER_MAX)
        if trend:
            more.update(_trend(el, source, base, out))
        item = make_item(source, title=title, now=now, feed=feed_url, url=url, guid=guid, address=sanitize_text(_short(address), 2048), **more)
        mine = keys(item)
        if seen.intersection(mine):
            out.problems["left out, twice in the feed"] += 1
            continue
        seen.update(mine)
        if wrong:
            out.problems[wrong] += 1
        if address and not url:
            out.problems["with an address that is not kept (not a plain public https address)"] += 1
        out.items.append(item)
    return out
