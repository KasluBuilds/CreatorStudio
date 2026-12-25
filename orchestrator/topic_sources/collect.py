"""One run: every chosen source once, one after another. Whatever goes wrong with one of them becomes its state and the next one is asked."""
from __future__ import annotations

import datetime as dt
import time
import uuid
from typing import Callable, Iterable
from urllib.parse import quote

from source_reading.web import ReadError, Web
from trends import FetchError, daily_top, open_client

from .feeds import TYPES, FeedError, Parsed, make_item, parse_feed
from .registry import ACCESS
from .store import Store, iso

MAX_REQUESTS, MAX_SECONDS = 70, 300.0
VIEWS_REQUESTS = 3                          # kept back for each Wikipedia list: a day that is not there yet is a request too
_BUDGET = ("REQUEST_BUDGET", "TIME_BUDGET")
_STATES = {"RATE_LIMITED": "rate_limited", "ROBOTS_REFUSED": "forbidden"}


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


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


def collect(store: Store, sources: Iterable[dict], *, web: Web | None = None, views=None, max_requests: int = MAX_REQUESTS, max_seconds: float = MAX_SECONDS,
            now: Callable[[], dt.datetime] = utc_now, clock: Callable[[], float] = time.monotonic) -> dict:
    """Asks `sources` (records of the registry) and returns this run as `Store.runs()` tells it. `web` and `views` (the client of
    `trends`) can be given for tests. Sources that waited longest come first, so a small budget reaches all of them in turn."""
    sources, run_id, end = list(sources), f"r-{uuid.uuid4().hex[:12]}", clock() + max_seconds
    kept_back = min(VIEWS_REQUESTS * sum(s["adapter"] == "wikipedia_views" for s in sources), max_requests)
    web = web or Web(max_requests=max_requests - kept_back, max_seconds=max_seconds, pdf=False)
    views = views or open_client(max_requests=kept_back, max_seconds=max_seconds)
    store.log("start", run_id, now())
    for source in sorted(sources, key=lambda s: store.last_asked(s["id"]) or ""):
        sid, more = source["id"], {}
        before = store.results(sid)
        previous = {k: before[-1][k] for k in ("state", "items")} if before else {"state": "not_tested", "items": 0}
        result = {"source": sid, "new_items": 0, "asked": False, **previous}
        never = ACCESS[source["access"]]
        if never:
            result.update(state=never, reason=f"never asked: {source['why'].removeprefix('never asked: ')}")
        elif clock() >= end:
            result.update(reason="not asked: the time of this run is used up; the previous result is kept")
        elif due := store.claim(sid, source["min_interval_s"], run_id, now()):
            result.update(reason=f"not due before {iso(due)}; the previous result is kept")
        else:
            try:
                if source["adapter"] == "wikipedia_views":
                    got = _views(source, views, now())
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
                    result.update(state=_STATES.get(exc.code, "unavailable"), reason=str(exc)[:300], items=0, asked=True)
                    if getattr(exc, "retry_after_s", None):
                        more = {"not_before": iso(now() + dt.timedelta(seconds=min(exc.retry_after_s, 7 * 86400)))}
            except OSError:
                raise                                    # the store itself cannot be written: no source could be remembered
            except Exception as exc:  # noqa: BLE001 - a fault in one adapter is the state of one source, not the end of the run
                result.update(state="unavailable", reason=f"INTERNAL_ERROR: {type(exc).__name__}", items=0, asked=True)
        store.log("result", run_id, now(), **result, **more)
    store.log("end", run_id, now())
    return next(r for r in store.runs() if r["run_id"] == run_id)
