"""One run: every chosen source once, one after another. Whatever goes wrong with one of them becomes its state and the next one is asked."""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Callable, Iterable, Mapping
from urllib.parse import quote

from research_providers.client import Transport, UrllibTransport, retry_after
from source_reading.web import ReadError, Web
from trends import FetchError, daily_top, open_client

from .feeds import TYPES, FeedError, Parsed, make_item, parse_feed
from .registry import ACCESS
from .store import Store, iso

MAX_REQUESTS, MAX_SECONDS = 70, 300.0
NEEDS = {"wikipedia_views": 3}              # requests a source may need: the newest days may not be there yet; else robots.txt and the feed
BUSY_PAUSE_S, LONGEST_PAUSE_S = 3600, 7 * 86400          # after 429 without a stated pause; no stated pause is followed for longer
_BUDGET = ("REQUEST_BUDGET", "TIME_BUDGET")
_STATES = {"RATE_LIMITED": "rate_limited", "ROBOTS_REFUSED": "forbidden"}


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class _Counted:
    """The transport of the `trends` client: its requests count in the budget of the run, and the pause a site asks for is kept,
    because `FetchError` does not tell it."""

    def __init__(self, inner: Transport | None, web: Web, now: Callable[[], dt.datetime]):
        self._inner, self._web, self._now, self.wish = inner, web, now, None

    def get(self, url: str, headers: Mapping[str, str], *, timeout_s: float, max_bytes: int):
        if not self._web.room():
            raise FetchError("REQUEST_BUDGET", "the budget of this run is used up")
        self._web.requests += 1
        self._inner = self._inner or UrllibTransport()
        a = self._inner.get(url, headers, timeout_s=timeout_s, max_bytes=max_bytes)
        self.wish = retry_after(a.headers.get("retry-after"), self._now().timestamp()) if a.status in (429, 503) else None
        return a


def _views(source: dict, client, now: dt.datetime) -> Parsed:
    got = daily_top(source["address"], client=client, today=now.date())
    out = Parsed()
    for x in got["articles"]:
        address = f"https://{source['address']}.wikipedia.org/wiki/{quote(x['title'].replace(' ', '_'), safe='')}"
        out.items.append(make_item(source, title=x["title"], now=now, feed="wikimedia.org pageviews/top", url=address, guid="", address=address,
                                   signals=[{"name": "article_views", "value": x["views"], "at_least": False, "unit": "views", "counted": got["counted"],
                                             "counted_by": got["counted_by"], "day": got["day"]}]))
    return out


def _verdict(source: dict, got: Parsed) -> tuple[str, str]:
    """State and reason of a source that answered with a readable list."""
    said = ", ".join(f"{n} {what}" for what, n in sorted(got.problems.items()))
    if not got.items:
        return "degraded", "the list is empty" + (f": {said}" if said else "")
    undated = sum(x["published"] is None for x in got.items) if source["kind"] != "article_views" else 0
    return "degraded" if undated else "operational", f"{len(got.items)} items" + (f"; {said}" if said else "")


def collect(store: Store, sources: Iterable[dict], *, web: Web | None = None, views: Transport | None = None, max_requests: int = MAX_REQUESTS, max_seconds: float = MAX_SECONDS,
            now: Callable[[], dt.datetime] = utc_now) -> dict:
    """Asks `sources` (records of the registry) and returns this run as `Store.runs()` tells it. `web` (it then holds the
    budget) and `views` (the transport for the Wikipedia lists) can be given for tests. Sources that waited longest come first, so a small budget reaches all of them in turn."""
    sources, run_id = list(sources), f"r-{uuid.uuid4().hex[:12]}"
    web = web or Web(max_requests=max_requests, max_seconds=max_seconds, pdf=False)
    counted = _Counted(views, web, now)
    client = open_client(counted, max_requests=max_requests, max_seconds=max_seconds)
    store.log("start", run_id, now())
    for source in sorted(sources, key=lambda s: store.last_asked(s["id"]) or ""):
        sid, more = source["id"], {}
        before = store.results(sid)
        previous = {k: before[-1][k] for k in ("state", "items")} if before else {"state": "not_tested", "items": 0}
        result = {"source": sid, "new_items": 0, "asked": False, **previous}
        never = ACCESS[source["access"]]
        if never:
            result.update(state=never, reason=f"never asked: {source['why'].removeprefix('never asked: ')}")
        elif not web.room(NEEDS.get(source["adapter"], 2)):
            result.update(reason="not asked: the requests or the time of this run are used up; the previous result is kept")
        elif due := store.claim(sid, source["min_interval_s"], run_id, now()):
            result.update(reason=f"not due before {iso(due)}; the previous result is kept")
        else:
            try:
                if source["adapter"] == "wikipedia_views":
                    got = _views(source, client, now())
                else:
                    page = web.page(source["address"], types=TYPES)
                    got = parse_feed(page.body, source, feed_url=page.final_url, now=now(), charset=page.charset)
                result.update(new_items=store.add(got.items, now()), items=len(got.items), asked=True)
                result["state"], result["reason"] = _verdict(source, got)
                more = {"problems": dict(got.problems)}
            except (ReadError, FetchError, FeedError) as exc:
                if exc.code in _BUDGET:
                    result.update(reason=f"not asked to the end: {exc.message}; the previous result is kept")
                else:
                    state = "rate_limited" if getattr(exc, "status", None) == 429 else _STATES.get(exc.code, "unavailable")
                    result.update(state=state, reason=str(exc)[:300], items=0, asked=True)
                    wish = counted.wish if isinstance(exc, FetchError) else getattr(exc, "retry_after_s", None)
                    if wish is None and state == "rate_limited":
                        wish = BUSY_PAUSE_S
                    if wish:
                        more = {"not_before": iso(now() + dt.timedelta(seconds=min(wish, LONGEST_PAUSE_S)))}
            except OSError:
                raise                                    # the store itself cannot be written: no source could be remembered
            except Exception as exc:  # noqa: BLE001 - a fault in one adapter is the state of one source, not the end of the run
                result.update(state="unavailable", reason=f"INTERNAL_ERROR: {type(exc).__name__}", items=0, asked=True)
        store.log("result", run_id, now(), **result, **more)
    store.log("end", run_id, now())
    return next(r for r in store.runs() if r["run_id"] == run_id)
