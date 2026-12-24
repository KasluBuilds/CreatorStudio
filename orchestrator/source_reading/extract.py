"""The readable text of a page. Menus, scripts and hidden parts are left out; the words themselves are never changed."""
from __future__ import annotations

import codecs
import datetime as dt
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser

from .web import Page, ReadError

BLOCKS = {"p", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "figcaption", "dd", "dt", "pre", "div", "section",
          "article", "main", "tr", "table", "ul", "ol", "body", "caption"}
SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside", "form", "button", "select", "textarea", "iframe",
        "object", "head", "math", "dialog", "cite"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?:\.0*)?(?![.\d])|"
                     r"(?:left|top|right|text-indent)\s*:\s*-\d{4}", re.I)
# lists of references, footnote numbers and page furniture: words on the page that are not the source's own statements
_FURNITURE = re.compile(r"(?<!\S)(?:(?:mw-)?references?(?:-(?:list|wrap|columns))?|reflist|bibliography|footnotes?|endnotes?|navbox|navigation|sidebar|"
                        r"breadcrumbs?|toc|catlinks|hatnote|mw-editsection|noprint|cookie-?(?:banner|notice|consent|bar)|comments?(?:-(?:list|area|section))?|"
                        r"related(?:-(?:posts|articles|links))?|share(?:-(?:buttons|bar|links))?|advert(?:isement)?s?)(?!\S)", re.I)
_UNSEEN = re.compile(r"(?<!\S)(?:sr-only|visually-hidden|visuallyhidden|screen-reader-text)(?!\S)", re.I)
_OPTIONAL_END = {"li", "p", "td", "th", "tr", "dd", "dt", "option", "optgroup", "tbody", "thead", "tfoot", "colgroup", "rt", "rp"}
_ESCAPES = {"unicode-escape", "raw-unicode-escape", "utf-7", "idna", "punycode"}       # not encodings of pages: they rewrite the text
_CHARSET = re.compile(rb"<meta[^>]{0,200}charset\s*=\s*[\"']?\s*([A-Za-z0-9_\-]{2,30})", re.I)
MIN_WORDS = 20
MAX_DEPTH = 2000
MAX_SECONDS = 10.0               # for taking one page apart


@dataclass(frozen=True)
class Text:
    title: str
    language: str
    published: str | None               # as the page states it, "YYYY-MM-DD"; None = it does not say
    text: str                           # blocks separated by an empty line
    hidden_parts: int = 0               # parts a visitor does not see, left out


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.now: list[str] = []
        self.stack: list[tuple[str, bool, bool]] = []  # (tag, starts a part that is left out, because it is hidden)
        self.open: Counter = Counter()
        self.data_blocks: list[str] = []               # what the page says about itself (JSON-LD)
        self.in_data = False
        self.skipping = 0
        self.title, self.in_title, self.language = [], False, ""
        self.meta: dict[str, str] = {}
        self.hidden = 0

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.now)).strip()
        if text:
            self.blocks.append(text)
        self.now = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in reversed(attrs)}       # of a repeated attribute the first one counts, as in a browser
        if tag == "script":
            self.in_data = "ld+json" in a.get("type", "").lower() and len(self.data_blocks) < 5
            if self.in_data:
                self.data_blocks.append("")
        if tag == "html":
            self.language = a.get("lang", "")
        if tag == "meta":
            name = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            self.meta.setdefault(name, a.get("content", ""))
        if tag == "title" and not self.title:
            self.in_title = True
        if tag == "br":
            self.now.append(" ")
        if tag in VOID:
            return
        if tag in BLOCKS:
            self._flush()
        hidden = "hidden" in a or a.get("aria-hidden", "").lower() == "true" or bool(_HIDDEN.search(a.get("style", ""))) \
            or bool(_UNSEEN.search(a.get("class", "")))
        self.hidden += hidden and not self.skipping
        furniture = tag not in ("html", "body", "main", "article") and (_FURNITURE.search(a.get("class", "")) or _FURNITURE.search(a.get("id", "")))
        out = tag in SKIP or hidden or bool(furniture) or a.get("role", "").lower() in ("navigation", "banner", "dialog", "search")
        if len(self.stack) >= MAX_DEPTH:
            raise ReadError("PAGE_NOT_READABLE", "the page is nested too deeply")
        self.stack.append((tag, out, hidden and tag not in _OPTIONAL_END))
        self.open[tag] += 1
        self.skipping += out

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in BLOCKS:
            self._flush()
        if tag == "script":
            self.in_data = False
        if not self.open[tag]:
            return
        for t, _, hidden in reversed(self.stack):
            if t == tag:
                break
            if hidden:                                       # a stray end tag does not end a hidden part
                return
        while True:                                          # close what was left open inside
            t, out, _ = self.stack.pop()
            self.open[t] -= 1
            self.skipping -= out
            if t == tag:
                break

    def handle_data(self, data):
        if self.in_data:
            self.data_blocks[-1] += data
        elif self.in_title:
            self.title.append(data)
        elif not self.skipping:
            self.now.append(data)


def _decode(page: Page) -> str:
    names = [page.charset]
    for bom, name in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if page.body.startswith(bom):
            names.insert(0, name)
    m = _CHARSET.search(page.body[:4096])
    names += [m[1].decode("ascii") if m else None, "utf-8"]
    for name in filter(None, names):
        try:
            if codecs.lookup(name).name.replace("_", "-") in _ESCAPES:
                continue
            text = page.body.decode("cp1252" if name.lower() in ("iso-8859-1", "latin-1", "latin1", "us-ascii") else name)
            text.encode("utf-8")                            # half characters cannot be stored
            return text.replace("\0", "")
        except (LookupError, UnicodeError, ValueError):
            continue
    raise ReadError("PAGE_NOT_READABLE", "the characters of the page cannot be decoded")


def _date(reader: _Reader) -> str | None:
    found = [reader.meta.get(k, "") for k in ("article:published_time", "citation_publication_date", "citation_date", "dc.date",
                                              "dc.date.issued", "date", "datepublished", "pubdate")]
    for block in reader.data_blocks:
        try:
            d = json.loads(block)
        except (ValueError, RecursionError):
            continue
        graph = d.get("@graph") if isinstance(d, dict) else None
        for x in (graph if isinstance(graph, list) else d if isinstance(d, list) else [d]):
            if isinstance(x, dict) and isinstance(x.get("datePublished"), str):
                found.append(x["datePublished"])
    for value in found:
        m = re.match(r"\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})", value)
        try:
            if m and int(m[1]) >= 1000:
                return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:                                  # 31 February
            continue
    return None


def extract(page: Page) -> Text:
    raw = _decode(page)
    if page.content_type == "text/plain":
        blocks = [re.sub(r"\s+", " ", b).strip() for b in re.split(r"\n\s*\n", raw)]
        title, language, published, hidden = "", "", None, 0
    else:
        r = _Reader()
        try:
            end = time.monotonic() + MAX_SECONDS
            for i in range(0, len(raw), 32768):
                r.feed(raw[i:i + 32768])
                if time.monotonic() > end:
                    raise ReadError("PAGE_NOT_READABLE", f"taking the page apart took more than {MAX_SECONDS:g} s")
            r.close()
        except (AssertionError, RecursionError, ValueError, OverflowError) as exc:
            raise ReadError("PAGE_NOT_READABLE", type(exc).__name__) from None
        r._flush()
        blocks, hidden = r.blocks, r.hidden
        title = re.sub(r"\s+", " ", "".join(r.title) or r.meta.get("og:title", "")).strip()
        language, published = re.sub(r"[^A-Za-z-]", "", r.language)[:12].lower(), _date(r)
    text = "\n\n".join(b for b in blocks if b)
    if len(text.split()) < MIN_WORDS:
        raise ReadError("NO_TEXT", "the page has almost no readable text (it may need a browser)")
    return Text(title, language, published, text, hidden)
