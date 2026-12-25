"""The only way this package reaches the network: one small, bounded, polite https client.

`Transport` performs exactly one GET and is injected, so tests never open a socket. `Client` owns every rule: the
exact host allowlist, redirects, retries, pauses, limits and the cache. The transport is treated as untrusted code.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import email.utils
import hashlib
import json
import os
import ssl
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol
from urllib.parse import urljoin, urlsplit

USER_AGENT = "CreatorStudio-research/0.1"      # generic on purpose: no e-mail, no person, no project
ALLOWED_HOSTS = frozenset({"hr.wikipedia.org", "en.wikipedia.org", "api.crossref.org", "www.ebi.ac.uk",
                           "export.arxiv.org"})
MAX_BYTES = 4_000_000
TIMEOUT_S = 20.0
MAX_ATTEMPTS = 3               # first try plus two retries, for 429 and 503 only
MAX_WAIT_S = 30.0              # a longer pause requested by a host ends the request instead of blocking the run
MAX_REDIRECTS = 2
MIN_INTERVAL_S = 1.0
HOST_INTERVAL_S = {"export.arxiv.org": 3.0,    # arXiv asks API users for one request every three seconds
                   "api.gdeltproject.org": 5.0}   # GDELT: one every five seconds
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


class FetchError(Exception):
    """A contained failure with a stable machine code. The message never carries a URL or a header."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}" if message else code)


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)    # names in lower case
    body: bytes = b""


class Transport(Protocol):
    def get(self, url: str, headers: Mapping[str, str], *, timeout_s: float, max_bytes: int) -> Response:
        """One GET. Must not follow redirects. May stop reading once more than `max_bytes` arrived."""
        ...


class UrllibTransport:
    """The real transport. The opener has an https handler (and the system proxy settings) and nothing else: no
    http, ftp or file handler, no redirect handler, no cookies and no authentication."""

    def __init__(self) -> None:
        self._opener = urllib.request.OpenerDirector()
        self._opener.add_handler(urllib.request.ProxyHandler())
        self._opener.add_handler(urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def get(self, url: str, headers: Mapping[str, str], *, timeout_s: float, max_bytes: int) -> Response:
        end = time.monotonic() + timeout_s
        resp = self._opener.open(urllib.request.Request(url, headers=dict(headers), method="GET"), timeout=timeout_s)
        if resp is None:
            raise FetchError("URL_NOT_ALLOWED", "no handler for this kind of address")
        with resp:
            chunks, size = [], 0
            while resp.status == 200 and size <= max_bytes:
                if time.monotonic() > end:          # the socket timeout alone would let a slow drip run for ever
                    raise TimeoutError("response took too long")
                chunk = resp.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, b"".join(chunks))


def check_url(url: str, hosts: frozenset[str] = ALLOWED_HOSTS) -> str:
    """https on the default port, a host that is exactly in `hosts`, no credentials. Returns the host."""
    try:
        p = urlsplit(url)
        host, port = (p.hostname or "").lower(), p.port
    except ValueError:
        raise FetchError("URL_NOT_ALLOWED", "address cannot be parsed") from None
    if p.scheme != "https" or p.username is not None or p.password is not None or port not in (None, 443):
        raise FetchError("URL_NOT_ALLOWED", "only plain https addresses are fetched")
    if host not in hosts:
        raise FetchError("HOST_NOT_ALLOWED", "host is not on the allowlist")
    return host


class ResponseCache:
    """Successful response bodies on disk, one JSON file per request, keyed by the request address. No headers are
    stored. A damaged, foreign or too old entry is a miss, never an error."""

    def __init__(self, directory: str | os.PathLike, max_age_s: float = 7 * 86400) -> None:
        self._dir, self._max_age = Path(directory), max_age_s

    def _path(self, url: str) -> Path:
        return self._dir / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".json")

    def get(self, url: str, now: float) -> Optional[tuple[bytes, float]]:
        try:
            path = self._path(url)
            if path.stat().st_size > 2 * MAX_BYTES:
                return None
            d = json.loads(path.read_text(encoding="utf-8"))
            body, stored = base64.b64decode(d["body"], validate=True), d["stored_at"]
            if d["url"] != url or d["sha256"] != hashlib.sha256(body).hexdigest() or not 0 <= now - stored <= self._max_age:
                return None
            return body, float(stored)
        except (OSError, ValueError, KeyError, TypeError, RecursionError, binascii.Error):
            return None

    def put(self, url: str, body: bytes, now: float) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        entry = {"url": url, "stored_at": now, "sha256": hashlib.sha256(body).hexdigest(),
                 "body": base64.b64encode(body).decode("ascii")}
        fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(entry, fh)
            os.replace(tmp, self._path(url))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


@dataclass(frozen=True)
class Fetched:
    value: Any
    cached_on: Optional[dt.date] = None        # the day it was really retrieved, when it came from the cache


class Client:
    """One run's https session: limits, pauses and counters live as long as this object. `extra_hosts`: exact host names
    of providers that are not used by default."""

    def __init__(self, transport: Transport, *, cache: Optional[ResponseCache] = None, max_requests: int = 25,
                 max_seconds: float = 180.0, clock: Callable[[], float] = time.monotonic,
                 sleep: Optional[Callable[[float], None]] = None, wall: Callable[[], float] = time.time,
                 extra_hosts: Iterable[str] = ()) -> None:
        self._hosts = ALLOWED_HOSTS | frozenset(extra_hosts)
        self._transport, self._cache, self._max_requests = transport, cache, max_requests
        self._clock, self._sleep, self._wall = clock, sleep or time.sleep, wall
        self._deadline = clock() + max_seconds
        self._not_before: dict[str, float] = {}
        self.requests = 0
        self.cache_hits = 0
        self.cache_problems: list[str] = []
        self.searches: list[dict] = []          # filled by the providers: one entry per search

    def fetch(self, url: str, parse: Callable[[bytes], Any], *, accept: str) -> Fetched:
        """GET and parse. Only a body that `parse` accepted is cached, so an error page is never kept."""
        check_url(url, self._hosts)
        hit = self._cache.get(url, self._wall()) if self._cache else None
        if hit:
            try:
                value = parse(hit[0])
                self.cache_hits += 1
                return Fetched(value, dt.date.fromtimestamp(hit[1]))
            except FetchError:
                pass                             # stored by an older parser: ask the source again
        body = self._get(url, accept)
        value = parse(body)
        if self._cache:
            try:
                self._cache.put(url, body, self._wall())
            except OSError as e:                 # the result is still good; only the next run is slower
                self.cache_problems.append(f"CACHE_WRITE_FAILED: {type(e).__name__}")
        return Fetched(value)

    def _get(self, url: str, accept: str) -> bytes:
        attempts = redirects = 0
        while True:
            host = check_url(url, self._hosts)
            timeout = self._wait_for_turn(host)
            self.requests += 1
            resp = self._send(url, accept, timeout)
            pause = HOST_INTERVAL_S.get(host, MIN_INTERVAL_S)
            self._not_before[host] = self._clock() + pause
            if resp.status == 200:
                return _checked_body(resp)
            if resp.status in _REDIRECTS:
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    raise FetchError("REDIRECT_NOT_ALLOWED", "too many redirects")
                url = _redirect_target(url, resp.headers.get("location"), host)
            elif resp.status in (429, 503):
                attempts += 1
                wait = retry_after(resp.headers.get("retry-after"), self._wall())
                self._not_before[host] = self._clock() + max(pause, 2.0 ** attempts if wait is None else wait)
                if attempts >= MAX_ATTEMPTS:
                    raise FetchError("RATE_LIMITED" if resp.status == 429 else "UNAVAILABLE",
                                     f"status {resp.status} after {attempts} attempts")
            else:
                raise FetchError("HTTP_STATUS", f"status {resp.status}")

    def _wait_for_turn(self, host: str) -> float:
        """Respect budgets and the host's pause; return the time this request may take."""
        if self.requests >= self._max_requests:
            raise FetchError("REQUEST_BUDGET", f"the limit of {self._max_requests} requests is used up")
        now = self._clock()
        wait = max(0.0, self._not_before.get(host, now) - now)
        if wait > MAX_WAIT_S:
            raise FetchError("RATE_LIMITED", f"the host asked for a pause of about {wait:.0f} s; try again later")
        left = self._deadline - now - wait
        if left <= 0:
            raise FetchError("TIME_BUDGET", "the time limit of this run is used up")
        if wait:
            self._sleep(wait)
        return min(TIMEOUT_S, left)

    def _send(self, url: str, accept: str, timeout: float) -> Response:
        # identity: a compressed answer could expand without limit, so it is neither asked for nor accepted
        headers = {"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "identity"}
        try:
            resp = self._transport.get(url, headers, timeout_s=timeout, max_bytes=MAX_BYTES)
        except FetchError:
            raise
        except Exception as e:  # noqa: BLE001 - whatever breaks in a transport is one failed source, not a crash
            reason = getattr(e, "reason", None)
            detail = f" ({type(reason).__name__})" if isinstance(reason, BaseException) else ""
            raise FetchError("NETWORK_ERROR", type(e).__name__ + detail) from None
        if not (isinstance(resp, Response) and isinstance(resp.body, bytes) and isinstance(resp.headers, Mapping)):
            raise FetchError("NETWORK_ERROR", "transport returned an invalid response")
        return resp


def retry_after(value: Optional[str], now: float) -> Optional[float]:
    """Seconds from a Retry-After header (a number or an HTTP date), or None when absent or unreadable."""
    text = (value or "").strip()
    if text.isascii() and text.isdigit():
        return float(text[:9])
    try:
        return max(0.0, email.utils.parsedate_to_datetime(text).timestamp() - now)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _redirect_target(url: str, location: Optional[str], host: str) -> str:
    try:
        target = urljoin(url, location or "")
        if location and check_url(target, frozenset({host})) == host:
            return target
    except (FetchError, ValueError):
        pass
    raise FetchError("REDIRECT_NOT_ALLOWED", "redirect to another host or an unusable address")


def _checked_body(resp: Response) -> bytes:
    if resp.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
        raise FetchError("ENCODING_NOT_ALLOWED", "compressed answer although none was requested")
    if len(resp.body) > MAX_BYTES:
        raise FetchError("TOO_LARGE", f"answer exceeds {MAX_BYTES} bytes")
    declared = resp.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and int(declared[:12]) != len(resp.body):
        raise FetchError("TRUNCATED", "answer length differs from the declared length")
    return resp.body
