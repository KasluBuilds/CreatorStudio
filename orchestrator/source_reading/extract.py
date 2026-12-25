"""The readable text of a page. Menus, scripts and hidden parts are left out; the words themselves are never changed."""
from __future__ import annotations

import codecs
import datetime as dt
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

from research.sources import normalize_url

from . import pdf
from .language import agree, detect
from .web import Page, ReadError, site

BLOCKS = {"p", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "figcaption", "dd", "dt", "pre", "div", "section",
          "article", "main", "tr", "table", "ul", "ol", "body", "caption"}
SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside", "form", "button", "select", "textarea", "iframe",
        "object", "head", "math", "dialog", "del", "s", "strike"}
LEFT_OUT = "[left out]"              # stands where a part of a sentence is missing; such a sentence is never quoted
_IN_SENTENCES = {"math", "object", "button"}         # left out, but they can be a word or a number of a sentence
_MARKS = re.compile(rf"(?:\s*{re.escape(LEFT_OUT)})+")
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
    language: str                       # as the page states it; "" = it does not say
    published: str | None               # as the page states it, "YYYY-MM-DD"; None = it does not say
    text: str                           # blocks separated by an empty line
    hidden_parts: int = 0               # parts a visitor does not see, left out
    detected: str = ""                  # hr, en or de, by counting small words; "" = not clear
    modified: str | None = None
    authors: tuple[str, ...] = ()
    publisher: str = ""
    journal: str = ""
    page_type: str = ""                 # what the page calls itself in its data block (NewsArticle, BlogPosting ...)
    canonical: str = ""                 # the main address the page names, not checked
    next_page: str = ""                 # what the page names as its continuation, not checked
    came_from: dict = field(default_factory=dict)          # value -> the place on the page that states it
    notes: tuple[str, ...] = ()         # what a person should know about this reading
    pages: tuple[tuple[int, int], ...] = ()                # PDF: (position in the text, page number)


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
        self.people: dict[str, list[str]] = {}         # the same for authors, which are often several
        self.canonical: list[str] = []
        self.next: list[str] = []
        self.hidden = 0
        self.cited: list[str] = []
        self.raised = False                            # at the start of a <sup>

    def _flush(self):
        text, cited = (re.sub(r"\s+", " ", "".join(x)).strip() for x in (self.now, self.cited))
        text = re.sub(rf"(?<=[.!?…]){_MARKS.pattern}|{_MARKS.pattern}$", "", _MARKS.sub(" " + LEFT_OUT, text)).strip()       # a button after a sentence is no loss
        if text and text != cited:                     # a block that is only a <cite> names a work and says nothing
            self.blocks.append(text)
        self.now, self.cited = [], []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in reversed(attrs)}       # of a repeated attribute the first one counts, as in a browser
        if tag == "script":
            self.in_data = "ld+json" in a.get("type", "").lower() and len(self.data_blocks) < 5
            if self.in_data:
                self.data_blocks.append("")
        if tag == "html":
            self.language = a.get("lang", "")
        if tag == "meta":
            name = (a.get("property") or a.get("name") or "").lower()       # not itemprop: that can belong to a comment on the page
            self.meta.setdefault(name, a.get("content", ""))
            self.people.setdefault(name, []).append(a.get("content", ""))
        if tag in ("link", "a") and a.get("href"):
            rel = a.get("rel", "").lower().split()
            if tag == "link" and "canonical" in rel and len(self.canonical) < 10:
                self.canonical.append(a["href"])
            if "next" in rel and len(self.next) < 10:
                self.next.append(a["href"])
        if tag == "title" and not self.title:
            self.in_title = True
        if tag == "br":
            self.now.append(" ")
        self.raised = tag == "sup" or self.raised and tag not in BLOCKS
        if not self.skipping and (tag in _IN_SENTENCES or tag == "img" and "math" in a.get("class", "")) and (tag != "button" or "".join(self.now).strip()):
            self.now.append(f" {LEFT_OUT} ")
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
        if tag == "sup":
            self.raised = False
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
            if self.raised and re.match(r"\s*[-+\u2212]?\d", data) and re.search(r"[\w)]$", "".join(self.now[-3:])):
                data = "^" + data.lstrip()                  # 10<sup>6</sup> is not 106
            self.raised = False
            self.now.append(data)
            if self.open["cite"]:
                self.cited.append(data)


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


def _statements(reader: _Reader) -> list[dict]:
    """The objects of the page's own data blocks (JSON-LD), those inside a @graph included."""
    out = []
    for block in reader.data_blocks:
        try:
            d = json.loads(block)
        except (ValueError, RecursionError):
            continue
        for x in d if isinstance(d, list) else [d]:
            if isinstance(x, dict):
                out += [y for y in x["@graph"] if isinstance(y, dict)] if isinstance(x.get("@graph"), list) else [x]
    return out


def _day(value: object) -> str | None:
    m = re.match(r"\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})", value) if isinstance(value, str) else None
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat() if m and int(m[1]) >= 1000 else None
    except ValueError:                                      # 31 February
        return None


def _names(value: object, known: dict[str, dict]) -> list[str]:
    """Names of a person or an organisation in JSON-LD: text, an object, a list of them, or a pointer to another object."""
    out = []
    for x in value if isinstance(value, list) else [value]:
        if isinstance(x, dict):
            x = x.get("name") or known.get(str(x.get("@id")), {}).get("name")
        if isinstance(x, str):
            out.append(x)
    return out


def _name(value: str) -> str:
    value = re.sub(r"\s+", " ", value.encode("utf-8", "replace").decode("utf-8")).strip()
    return "" if "://" in value or not re.search(r"[^\W\d_]", value) else value[:200]     # an address of a profile is not a name


_WORKS = re.compile(r"(?:Article|Posting|WebPage|Report|Book|Chapter|Thesis|CreativeWork|HowTo|Recipe)$")


def _of_this_page(works: list[dict], addresses: set[str], base: str) -> list[dict]:
    """The works that are this page and not one it links to or shows beside it: by their address, or, when only one work (besides
    the page as such) is described and it names no address, that one. Otherwise none."""
    def named(x):
        whole = x.get("mainEntityOfPage")
        found = [x.get("url"), *((whole.get("@id"), whole.get("url")) if isinstance(whole, dict) else (whole,))]
        found = [v for v in found if isinstance(v, str) and v.strip()] or [v for v in [x.get("@id")] if isinstance(v, str) and "://" in v]
        return {normalize_url(_join(base, v)) for v in found} - {""}
    alone = [x for x in works if x.get("@type") != "WebPage"] or works
    return [x for x in works if named(x) & addresses or len(alone) == 1 and x is alone[0] and not named(x)]


def _about(reader: _Reader, address: str) -> dict:
    """What the page says about itself. Nothing is guessed: a value that is not stated is missing, and `came_from` names the place."""
    data = _statements(reader)
    known = {str(x["@id"]): x for x in data if "@id" in x and "name" in x}
    kinds = [(x, [t for t in (x.get("@type") if isinstance(x.get("@type"), list) else [x.get("@type")]) if isinstance(t, str)]) for x in data]
    links = {_join(address, x) for x in reader.canonical} - {""}
    here = {normalize_url(x) for x in (address, *(links if len(links) == 1 and site(next(iter(links))) == site(address) else ()))}
    works = _of_this_page([x for x, types in kinds if not types or any(_WORKS.search(t) for t in types)], here, address)      # not a comment, a shop or a person
    works.sort(key=lambda x: x.get("@type") == "WebPage")                      # what the article says about itself goes first
    out: dict = {"came_from": {}, "notes": []}

    def first(name, *places):
        for place, value in places:
            if value:
                out[name], out["came_from"][name] = value, place
                return

    def meta(*names, clean=_name):
        return [(f"meta {n}", clean(reader.meta.get(n, ""))) for n in names]

    def stated(key, among, clean):
        return [(f"JSON-LD {key}", clean(x.get(key))) for x in among]

    def people(value):
        return tuple(dict.fromkeys(filter(None, map(_name, _names(value, known)))))[:20]
    first("published", *meta("article:published_time", "citation_publication_date", "citation_date", "dc.date", "dc.date.issued", "date",
                             "datepublished", "pubdate", clean=_day), *stated("datePublished", works, _day))
    first("modified", *meta("article:modified_time", "og:updated_time", "datemodified", "dcterms.modified", clean=_day), *stated("dateModified", works, _day))
    first("authors", *((f"meta {n}", people(reader.people.get(n, []))) for n in ("citation_author", "author", "dc.creator", "article:author")),
          *stated("author", works, people))
    first("publisher", *meta("citation_publisher", "dc.publisher"), *stated("publisher", works, lambda v: next(iter(people(v)), "")),
          *meta("og:site_name", "application-name"))
    first("journal", *meta("citation_journal_title"))
    first("language", ("html lang", _code(reader.language)), *meta("og:locale", clean=_code), *stated("inLanguage", works, _code))
    first("page_type", *(("JSON-LD @type", t) for x, types in kinds if any(x is w for w in works) for t in types if t != "WebPage" and t.isascii() and len(t) < 60 and
                         (_WORKS.search(t) or t in ("QAPage", "DiscussionForumPosting"))))
    if len(links) == 1:
        out["canonical"] = links.pop()
    elif links:
        out["notes"].append("the page names several main addresses; none was used")
    out["next_page"] = next(filter(None, (_join(address, x) for x in reader.next if not x.startswith("#"))), "")
    if any(str(x.get("isAccessibleForFree")).lower() == "false" for x in works):
        out["notes"].append("the site says the full text is not free: what was read may be only a part")
    return out


def _join(address: str, link: str) -> str:
    try:
        return urljoin(address, link.strip()) if link.strip() else ""
    except ValueError:
        return ""


def _code(value: object) -> str:
    """A language code, "hr" or "en-us"."""
    text = re.sub(r"[^A-Za-z-]", "", value.replace("_", "-"))[:12].lower() if isinstance(value, str) else ""
    return text if re.match(r"[a-z]{2,3}(?:-|$)", text) else ""


def extract(page: Page) -> Text:
    """Raises ReadError when the page has no readable text."""
    about: dict = {"came_from": {}, "notes": []}
    marks, title, hidden = [], "", 0
    if page.content_type == "application/pdf":
        got = pdf.read_pages(page.body)
        numbered, about["notes"] = pdf.clean_pages(got)
        blocks = [b for _, b in numbered]
        at = 0
        for number, b in numbered:
            if not marks or marks[-1][1] != number:
                marks.append((at, number))
            at += len(b) + 2
        title = re.sub(r"\s+", " ", got["title"]).strip()
        for name, value in (("authors", tuple(filter(None, [_name(got["authors"])]))), ("language", _code(got["language"]))):
            if value:
                about[name], about["came_from"][name] = value, "properties of the PDF file"
    elif page.content_type == "text/plain":
        blocks = [re.sub(r"\s+", " ", b).strip() for b in re.split(r"\n\s*\n", _decode(page))]
    else:
        raw = _decode(page)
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
        about = _about(r, page.final_url)
    text = "\n\n".join(b for b in blocks if b)
    if len(text.split()) < MIN_WORDS:
        raise ReadError("NO_TEXT", "the page has almost no readable text (it may need a browser)" if not marks else
                        f"the PDF has almost no text ({'; '.join(about['notes']) or 'probably scanned pictures'}); read it yourself")
    detected, notes = detect(text), about.pop("notes")
    if not agree(about.get("language", ""), detected):
        notes.append(f"the page says its language is {about['language']}, its words look like {detected}")
    return Text(title, about.pop("language", ""), about.pop("published", None), text, hidden, detected=detected, notes=tuple(notes),
                pages=tuple(marks), **about)
