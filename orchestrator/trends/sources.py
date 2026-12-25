"""The three places that count something daily and tell it without a key: Wikimedia (page views), GDELT (news articles) and
Hacker News (stories). Every number keeps its meaning: a view is not a viewer, and a news article is not popularity."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import unicodedata
from collections import Counter
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlencode

from research.safety import TITLE_MAX, sanitize_text
from research_providers import FetchError, QueryRejected, Response, query_words

from .signals import BEFORE_DAYS, RECENT_DAYS, Point, Signal, change

EDITIONS = ("en", "hr")
NEWS_HOST, STORIES_HOST = "api.gdeltproject.org", "hn.algolia.com"
_SAID = re.compile(r"\w+(?:[-'’.]\w+)*[+#]*")            # a word as `query_words` sees it, with the signs it drops: "C++" is not "c"


def _own_client():
    """A copy of the `research_providers` client module with the hosts of this package on its allowlist. The original list stays
    closed. To be replaced by `Client(extra_hosts=...)` once that exists on main."""
    spec = importlib.util.find_spec("research_providers.client")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ALLOWED_HOSTS = frozenset({"wikimedia.org", *(f"{e}.wikipedia.org" for e in EDITIONS), NEWS_HOST, STORIES_HOST})
    module.FetchError, module.Response = FetchError, Response       # the same classes, so transports and errors fit both
    module.HOST_INTERVAL_S = {NEWS_HOST: 5.0}                 # GDELT asks for at most one request every five seconds
    return module


net = _own_client()


def open_client(transport=None, *, cache_dir=None, max_requests: int = 15, max_seconds: float = 120.0, **kw):
    """One run: budgets, pauses and the cache live as long as this object. Without a `transport` the real network is used."""
    return net.Client(transport or net.UrllibTransport(), cache=net.ResponseCache(cache_dir) if cache_dir is not None else None,
                      max_requests=max_requests, max_seconds=max_seconds, **kw)


# ------------------------------------------------------------------ reading answers
def _json(body: bytes) -> dict:
    try:
        d = json.loads(body)
    except (ValueError, RecursionError):
        d = None
    if not isinstance(d, dict):
        raise FetchError("BAD_RESPONSE", "answer is not a JSON object")
    return d


def _rows(value: Any) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise FetchError("BAD_RESPONSE", "answer has no list of numbers")
    return value


def _number(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e15 or value != int(value):
        raise FetchError("BAD_RESPONSE", "a number in the answer is not a count")
    return int(value)


def _day(value: Any) -> str:
    try:
        if not isinstance(value, str):
            raise TypeError
        return dt.date(int(value[:4]), int(value[4:6]), int(value[6:8])).isoformat()
    except (ValueError, TypeError):
        raise FetchError("BAD_RESPONSE", "a day in the answer is not a date") from None


def _points(rows: list[tuple[str, int, int | None]]) -> list[Point]:
    if len({day for day, _, _ in rows}) != len(rows):
        raise FetchError("BAD_RESPONSE", "a day appears twice")
    return [Point(*r) for r in sorted(rows)]


def _views(body: bytes) -> list[Point]:
    return _points([(_day(x.get("timestamp")), _number(x.get("views")), None) for x in _rows(_json(body).get("items"))])


def _news(body: bytes) -> list[Point]:
    if not body.lstrip().startswith(b"{"):                    # GDELT refuses in plain text with status 200
        raise FetchError(*(("RATE_LIMITED", "GDELT asks for fewer requests; try again later") if b"limit requests" in body[:300] else ("API_ERROR", "GDELT refused the query")))
    lines = _rows(_json(body).get("timeline", []))            # {} is its answer for "nothing found"
    return _points([(_day(x.get("date")), _number(x.get("value")), _number(x["norm"]) if "norm" in x else None) for x in _rows(lines[0].get("data"))]) if lines else []


def _article(body: bytes) -> str:
    """The article a name leads to. FetchError when there is none, with what the search offers instead."""
    d = _json(body)
    if "error" in d or not isinstance(d.get("query"), dict):
        raise FetchError("API_ERROR", "Wikipedia refused the query")
    page = next(iter(_rows(d["query"].get("pages", []))), {})
    title, several = page.get("title"), "disambiguation" in (page.get("pageprops") or {})
    if isinstance(title, str) and title and not several and "missing" not in page and "invalid" not in page:
        return title
    others = [sanitize_text(x.get("title") or "", TITLE_MAX) for x in _rows(d["query"].get("search", [])) if x.get("title") != title]
    hint = "; the search offers " + " and ".join(f'"{x}"' for x in others) + ": name one if it is the subject" if others else ""
    raise FetchError("NO_ARTICLE", ("this name stands for several things" if several else "no article has this name") + hint)


# ------------------------------------------------------------------ signals
def _all_words(text: str, shortest: int = 1) -> list[str]:
    """The words to search. FetchError when one of `text` could not be sent: without it another subject would be counted."""
    sent = [w for w in query_words(text) if len(w) >= shortest]
    left_out = [w for w in dict.fromkeys(_SAID.findall(unicodedata.normalize("NFC", text).lower())) if w not in sent]
    if left_out:
        raise FetchError("WORDS_LEFT_OUT", f"this search cannot take {', '.join(left_out)}, and without that it would count another subject; give other words for it (--words)")
    return sent


def _signal(base: Signal, measure: Callable[[], tuple[str, list[Point], Any]], newest: dt.date) -> Signal:
    """`base` with its numbers, or with the reason why there are none. `measure` gives (subject, numbers, answer)."""
    try:
        subject, points, got = measure()
    except (FetchError, QueryRejected) as e:
        return Signal(**{**vars(base), "reason": "the words cannot be sent to a public service" if isinstance(e, QueryRejected) else str(e)})
    return Signal(**{**vars(base), **change(points, newest), "subject": subject, "series": tuple(points), "from_cache": got.cached_on is not None,
                     "fetched_on": str(got.cached_on or dt.datetime.now(dt.timezone.utc).date())})


def _wikipedia(client, edition: str, name: str, today: dt.date) -> Signal:
    last = today - dt.timedelta(1)
    first = last - dt.timedelta(RECENT_DAYS + BEFORE_DAYS + 5)  # the newest days arrive late

    def measure():
        title = client.fetch(f"https://{edition}.wikipedia.org/w/api.php?" + urlencode({
            "action": "query", "format": "json", "formatversion": 2, "redirects": 1, "titles": name.replace("|", " "), "prop": "pageprops", "ppprop": "disambiguation",
            "list": "search", "srsearch": " ".join(query_words(name)), "srnamespace": 0, "srlimit": 2}), _article, accept="application/json").value
        got = client.fetch(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{edition}.wikipedia.org/all-access/user/"
                           f"{quote(title.replace(' ', '_'), safe='')}/daily/{first:%Y%m%d}/{last:%Y%m%d}", _views, accept="application/json")
        return sanitize_text(title, TITLE_MAX), got.value, got
    return _signal(Signal(f"wikipedia-{edition}", name, f"views of this article on {edition}.wikipedia.org by people (known bots left out); a view is not a viewer",
                          "Wikimedia Foundation", "views per day"), measure, last)


def _gdelt(client, words: str, today: dt.date) -> Signal:
    last = today - dt.timedelta(1)
    first = last - dt.timedelta(RECENT_DAYS + BEFORE_DAYS)

    def measure():
        sent = _all_words(words, 3)                            # it refuses shorter words
        said = [w if w.isalnum() else f'"{w}"' for w in sent]
        got = client.fetch(f"https://{NEWS_HOST}/api/v2/doc/doc?" + urlencode({"query": " ".join(said), "mode": "TimelineVolRaw", "format": "json", "startdatetime": f"{first:%Y%m%d}000000",
                                                                               "enddatetime": f"{last:%Y%m%d}235959"}), _news, accept="application/json")
        return " ".join(sent), [p for p in got.value if str(first) <= p.day <= str(last)], got
    return _signal(Signal("news", words, "news articles on the web that contain all these words, out of all that GDELT watched that day; attention of editors, not of viewers",
                          "GDELT Project", "articles per day"), measure, last)


def _stories(client, words: str, today: dt.date) -> Signal:
    last = today - dt.timedelta(1)
    first = last - dt.timedelta(RECENT_DAYS + BEFORE_DAYS - 1)
    start, end = (int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) for d in (first, today))

    def parse(body):
        d = _json(body)
        hits = _rows(d.get("hits"))
        if _number(d.get("nbHits")) > len(hits):
            raise FetchError("TOO_MANY", "more stories than one answer holds; the days cannot be counted")
        times = [_number(x.get("created_at_i")) for x in hits]
        if not all(start <= t < end for t in times):
            raise FetchError("BAD_RESPONSE", "a story is not from the days that were asked for")
        count = Counter(dt.datetime.fromtimestamp(t, dt.timezone.utc).date() for t in times)
        return [Point(str(d), count[d]) for d in (first + dt.timedelta(i) for i in range(RECENT_DAYS + BEFORE_DAYS))]

    def measure():
        sent = " ".join(_all_words(words))
        got = client.fetch(f"https://{STORIES_HOST}/api/v1/search_by_date?" + urlencode({
            "query": sent, "tags": "story", "restrictSearchableAttributes": "title", "typoTolerance": "false", "hitsPerPage": 1000,
            "attributesToRetrieve": "created_at_i", "attributesToHighlight": "", "numericFilters": f"created_at_i>={start},created_at_i<{end}"}), parse, accept="application/json")
        return sent, got.value, got
    return _signal(Signal("hackernews", words, "stories posted on Hacker News with all these words in the title; one technical community", "Hacker News (Algolia index)", "stories per day"), measure, last)


def look(topic: str, *, articles: Mapping[str, str] | None = None, words: str = "", client=None, today: dt.date | None = None) -> list[Signal]:
    """The four signals for a topic. `articles`: edition -> name of its Wikipedia article when it differs from the topic. `words`:
    English words for news and Hacker News when the topic is in another language. A source that fails is one unavailable signal."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("a topic is needed")
    unknown = set(articles or {}) - set(EDITIONS)
    if unknown:
        raise ValueError(f"unknown Wikipedia edition: {', '.join(sorted(unknown))} (there are {', '.join(EDITIONS)})")
    client, today = client or open_client(), today or dt.datetime.now(dt.timezone.utc).date()
    topic, words = sanitize_text(topic, TITLE_MAX), sanitize_text(words, TITLE_MAX)
    return [*(_wikipedia(client, e, sanitize_text((articles or {}).get(e) or topic, TITLE_MAX), today) for e in EDITIONS),
            _gdelt(client, words or topic, today), _stories(client, words or topic, today)]


_NOT_ARTICLES = re.compile(r"(?:Main_Page|Glavna_stranica|-|index\.html?|(?:Special|Wikipedia|User|File|Help|Portal|Template|Category|Talk|Posebno|Wikipedija|Suradnik|Suradnica|Datoteka|Pomoć|Predložak|"
                           r"Kategorija|Razgovor)(?:_talk)?:.*)", re.I)


def daily_top(edition: str, *, client=None, today: dt.date | None = None, limit: int = 50) -> dict:
    """The most viewed articles of one edition on the newest day there is, for finding topics. One day says nothing about a direction."""
    if edition not in EDITIONS:
        raise ValueError(f"unknown Wikipedia edition (there are {', '.join(EDITIONS)})")
    client, today = client or open_client(), today or dt.datetime.now(dt.timezone.utc).date()

    def parse(body):
        items = _rows(_json(body).get("items"))
        rows = _rows(items[0].get("articles")) if items else []
        return [(sanitize_text(str(x.get("article") or ""), TITLE_MAX), _number(x.get("views"))) for x in rows]
    for back in (1, 2, 3):                                     # the list of a day appears some hours after it ended
        day = today - dt.timedelta(back)
        try:
            got = client.fetch(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{edition}.wikipedia.org/all-access/{day:%Y/%m/%d}", parse, accept="application/json")
            break
        except FetchError as e:
            if e.message != "status 404" or back == 3:
                raise
    rows = [{"title": t.replace("_", " "), "views": v} for t, v in got.value if t and not _NOT_ARTICLES.fullmatch(t)]
    return {"edition": edition, "day": str(day), "counted": f"views of articles on {edition}.wikipedia.org on this day", "counted_by": "Wikimedia Foundation",
            "fetched_on": str(got.cached_on or dt.datetime.now(dt.timezone.utc).date()), "articles": rows[:limit]}
