"""Fetching one public page: https only, public addresses only, robots.txt respected, everything bounded.

The `research_providers` client may only talk to a few known hosts. Sources live anywhere, so here the host is free and the
address behind it is checked instead: the connection goes to the very address that was checked, so a name cannot point
somewhere else a moment later.
"""
from __future__ import annotations

import http.client
import importlib.util
import ipaddress
import socket
import ssl
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Callable, Mapping, Protocol
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from research.sources import url_problems
from research_providers.client import retry_after

USER_AGENT = "CreatorStudio-research/0.1"          # generic on purpose: no e-mail, no person, no project
MAX_BYTES = 4_000_000
PDF_BYTES = 15_000_000
ROBOTS_BYTES = 512_000
TIMEOUT_S = 20.0
MAX_REDIRECTS = 4
MIN_INTERVAL_S = 1.0
MAX_WAIT_S = 30.0
MAX_ATTEMPTS = 3                 # for 429 and 503
MAX_TIMEOUTS = 2                 # a site that says nothing twice is left alone
TYPES = ("text/html", "application/xhtml+xml", "text/plain")
PDF = "application/pdf"
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


class ReadError(Exception):
    """One source that could not be read. `code` is stable; the message never carries an address. `retry_after_s`: the pause
    the site asked for with 429 or 503, None when it named none. `status`: the status of the answer, where that is the reason."""

    def __init__(self, code: str, message: str = "", retry_after_s: float | None = None, status: int | None = None):
        self.code, self.message, self.retry_after_s, self.status = code, message, retry_after_s, status
        super().__init__(f"{code}: {message}" if message else code)


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)       # names in lower case
    body: bytes = b""


class Transport(Protocol):
    def get(self, url: str, headers: Mapping[str, str], *, timeout_s: float, max_bytes: int) -> Answer:
        """One GET without following redirects. May stop once more than `max_bytes` arrived."""
        ...


def check_url(url: str) -> str:
    """The address without its fragment. https on the default port, no login, a real host name."""
    try:
        p = urlsplit(url.strip())
        host, port = (p.hostname or "").lower(), p.port
    except (ValueError, AttributeError):
        raise ReadError("URL_NOT_ALLOWED", "the address cannot be parsed") from None
    if p.scheme != "https" or p.username is not None or p.password is not None or port not in (None, 443):
        raise ReadError("URL_NOT_ALLOWED", "only plain https addresses are read")
    if any(ord(c) <= 32 or ord(c) == 127 for c in url.strip()) or "." not in host or host.endswith((".local", ".internal", ".localhost")):
        raise ReadError("URL_NOT_ALLOWED", "not a public address")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        safe = "/%:@!$&'()*+,;=~?[]"
        url = urlunsplit((p.scheme, p.netloc, quote(p.path, safe) or "/", quote(p.query, safe), ""))
        problems = url_problems(url)                       # too long, or it carries a key: such an address may not be stored
        if problems:
            raise ReadError("URL_NOT_ALLOWED", problems[0][0])
        return url
    raise ReadError("URL_NOT_ALLOWED", "a bare number address is not a source")


_VARIANTS = {"www", "m", "mobile", "amp"}


def site(url: str) -> str:
    """Two pages of one site are one voice, also when one of them is made for a telephone."""
    labels = (urlsplit(url).hostname or "").split(".")
    return ".".join([x for x in labels[:-2] if x not in _VARIANTS] + labels[-2:])


def _target(url: str, answer: Answer) -> str:
    """Where a redirect leads. Headers arrive as Latin-1, while sites send UTF-8 in them."""
    location = answer.headers.get("location") or "x:"
    try:
        location = location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    return check_url(urljoin(url, location))


def public_address(host: str, resolve: Callable | None = None) -> str:
    """An address of `host`; refused when any of them is not public, so a name cannot lead into the home network."""
    try:
        found = {row[4][0] for row in (resolve or socket.getaddrinfo)(host, 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise ReadError("NETWORK_ERROR", "the host name was not found") from None
    addresses = [ipaddress.ip_address(a.split("%")[0]) for a in sorted(found)]
    if not addresses or not all(a.is_global and not a.is_multicast and (a.version == 4 or a in _PUBLIC_V6) and not _wrapped_private(a) for a in addresses):
        raise ReadError("ADDRESS_NOT_PUBLIC", "the host name leads to an address that is not public")
    return str(next((a for a in addresses if a.version == 4), addresses[0]))


_PUBLIC_V6 = ipaddress.ip_network("2000::/3")


def _wrapped_private(a) -> bool:
    """IPv6 forms that carry an IPv4 address."""
    if a.version == 4:
        return False
    inner = a.sixtofour or (a.teredo[1] if a.teredo else None)
    return inner is not None and not inner.is_global


def within(seconds: float, work: Callable, give_up: Callable[[], None]):
    """The result of `work()`, or TimeoutError once the time is up, whatever is being waited for. A socket's own timeout starts
    again with every byte, and looking up a name has none."""
    box: list = []

    def run():
        try:
            box.append((work(), None))
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            box.append((None, exc))
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not box:
        give_up()                                  # the thread ends at its next read
        raise TimeoutError
    result, error = box[0]
    if error is not None:
        raise error
    return result


class HttpsTransport:
    """The real network. Connects to the checked address and verifies the certificate for the host name. No proxy, no
    cookies, no login."""

    def __init__(self):
        self._tls = ssl.create_default_context()

    def get(self, url: str, headers: Mapping[str, str], *, timeout_s: float, max_bytes: int) -> Answer:
        p = urlsplit(url)
        host = p.hostname.encode("idna").decode("ascii")
        conn = http.client.HTTPSConnection(host, 443, timeout=timeout_s, context=self._tls)
        stopped = threading.Event()

        def work() -> Answer:
            try:
                raw = socket.create_connection((public_address(host), 443), timeout=timeout_s)
                try:
                    conn.sock = self._tls.wrap_socket(raw, server_hostname=host)
                except BaseException:
                    raw.close()
                    raise
                conn.request("GET", urlunsplit(("", "", p.path or "/", p.query, "")), headers=dict(headers))
                resp = conn.getresponse()
                chunks, size = [], 0
                while resp.status == 200 and size <= max_bytes and not stopped.is_set():
                    chunk = resp.read1(65536)
                    if not chunk:
                        if resp.length:
                            raise ReadError("NETWORK_ERROR", "the page arrived incomplete")
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                return Answer(resp.status, {k.lower(): v for k, v in resp.headers.items()}, b"".join(chunks))
            finally:
                conn.close()

        def give_up() -> None:
            stopped.set()
            try:
                socket.socket.shutdown(conn.sock, socket.SHUT_RDWR)     # the plain socket's method: the TLS one is not safe from here
            except (OSError, TypeError):
                pass
        return within(timeout_s, work, give_up)


@dataclass(frozen=True)
class Page:
    requested_url: str
    final_url: str
    content_type: str
    charset: str | None
    body: bytes


class Web:
    """One run: limits, pauses and robots.txt answers live as long as this object. `pdf`: accept PDF files; by default when
    the optional reader is installed."""

    def __init__(self, transport: Transport | None = None, *, max_requests: int = 40, max_seconds: float = 180.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, pdf: bool | None = None,
                 wall: Callable[[], float] = time.time):
        self._pdf = importlib.util.find_spec("pymupdf") is not None if pdf is None else pdf
        self._wall = wall
        self._transport, self._clock, self._sleep = transport or HttpsTransport(), clock, sleep
        self._max_requests, self._deadline = max_requests, clock() + max_seconds
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self._not_before: dict[str, float] = {}
        self._pause: dict[str, float] = {}
        self.requests = 0
        self.retries = 0                 # requests that were asked again after 429, 503 or silence; also counted in `requests`

    def room(self, requests: int = 1) -> bool:
        """Whether the budget of this run still allows so many requests."""
        return self.requests + requests <= self._max_requests and self._clock() < self._deadline

    def page(self, url: str, *, types: tuple[str, ...] | None = None) -> Page:
        """The page itself. Raises ReadError with the reason when it may not or cannot be read. `types`: accept exactly these
        content types instead of the usual ones (for feeds)."""
        start = url = check_url(url)
        pdf, allowed = self._pdf and types is None, types or TYPES
        for _ in range(MAX_REDIRECTS + 1):
            self._ask_robots(url)
            a = self._get(url, ", ".join((*allowed, PDF) if pdf else allowed), PDF_BYTES if pdf else MAX_BYTES)
            if a.status in _REDIRECTS:
                url = _target(url, a)
                continue
            if a.status in (401, 402, 403, 407, 451):
                raise ReadError("ACCESS_REFUSED", f"status {a.status}: the site does not give this page to us")
            if a.status in (404, 410):
                raise ReadError("NOT_FOUND", f"status {a.status}")
            if a.status in (429, 503):
                raise ReadError("RATE_LIMITED" if a.status == 429 else "UNAVAILABLE", f"status {a.status}: the site asks to come back later",
                                retry_after(a.headers.get("retry-after"), self._wall()), a.status)
            if a.status != 200:
                raise ReadError("HTTP_STATUS", f"status {a.status}")
            kind, _, rest = a.headers.get("content-type", "").partition(";")
            if kind.strip().lower() == PDF and not pdf and types is None:
                raise ReadError("TYPE_NOT_READABLE", "application/pdf: open it yourself (the optional PDF reader pymupdf is not installed)")
            if kind.strip().lower() not in ((*allowed, PDF) if pdf else allowed):
                raise ReadError("TYPE_NOT_READABLE", f"{kind.strip().lower()[:60] or 'no type given'}: open it yourself")
            if kind.strip().lower() != PDF and len(a.body) > MAX_BYTES:
                raise ReadError("TOO_LARGE", f"more than {MAX_BYTES} bytes")
            charset = next((x.split("=", 1)[1].strip(" \"'") for x in rest.split(";") if x.strip().lower().startswith("charset=")), None)
            return Page(start, url, kind.strip().lower(), charset, a.body)
        raise ReadError("TOO_MANY_REDIRECTS")

    def _ask_robots(self, url: str) -> None:
        p = urlsplit(url)
        rules = self._robots.get(p.netloc)
        if rules is None:
            rules = urllib.robotparser.RobotFileParser()
            target = urlunsplit((p.scheme, p.netloc, "/robots.txt", "", ""))
            for _ in range(MAX_REDIRECTS + 1):
                a = self._get(target, "text/plain", ROBOTS_BYTES)
                if a.status not in _REDIRECTS:
                    break
                target = _target(target, a)
            if a.status == 200:
                rules.parse(a.body.decode("utf-8-sig", "replace").splitlines())
            elif 400 <= a.status < 500 and a.status != 429:      # the site has no rules (RFC 9309)
                rules.allow_all = True
            else:                                                 # rules exist but cannot be read now: stay away
                raise ReadError("ROBOTS_UNREADABLE", f"status {a.status}", retry_after(a.headers.get("retry-after"), self._wall()), a.status)
            self._robots[p.netloc] = rules
            delay = rules.crawl_delay(USER_AGENT) if a.status == 200 else None
            if delay:
                self._pause[p.hostname] = min(max(float(delay), MIN_INTERVAL_S), MAX_WAIT_S)
                self._not_before[p.hostname] = self._clock() + self._pause[p.hostname]
        if not rules.can_fetch(USER_AGENT, url):
            raise ReadError("ROBOTS_REFUSED", "the site asks programs not to read this page")

    def _get(self, url: str, accept: str, limit: int) -> Answer:
        """One answer. 429, 503 and silence are asked again a few times, as late as the site wishes; a site that wishes for a
        long pause is left alone for the rest of the run."""
        host = urlsplit(url).hostname
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                a, silent = self._once(url, accept, limit), None
            except ReadError as exc:
                if exc.code != "TIMEOUT":
                    raise
                a, silent, wish = None, exc, None
            else:
                if a.status not in (429, 503):
                    return a
                wish = retry_after(a.headers.get("retry-after"), self._wall())
            self._not_before[host] = self._clock() + max(self._pause.get(host, MIN_INTERVAL_S), 2.0 ** attempt if wish is None else wish)
            wait = self._not_before[host] - self._clock()
            if attempt >= (MAX_TIMEOUTS if silent else MAX_ATTEMPTS) or wait > MAX_WAIT_S or self.requests >= self._max_requests \
                    or self._clock() + wait >= self._deadline:
                break
            self.retries += 1
        if silent:
            raise silent
        return a

    def _once(self, url: str, accept: str, limit: int) -> Answer:
        host = urlsplit(url).hostname
        if self.requests >= self._max_requests:
            raise ReadError("REQUEST_BUDGET", f"the limit of {self._max_requests} requests is used up")
        wait = max(0.0, self._not_before.get(host, 0.0) - self._clock()) if host in self._not_before else 0.0
        left = self._deadline - self._clock() - wait
        if wait > MAX_WAIT_S:
            raise ReadError("RATE_LIMITED", f"the site asked for a pause of about {wait:.0f} s", wait)
        if left <= 0:
            raise ReadError("TIME_BUDGET", "the time limit of this run is used up")
        if wait:
            self._sleep(wait)
        self.requests += 1
        try:
            # identity: a compressed answer could expand without limit
            a = self._transport.get(url, {"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "identity"},
                                    timeout_s=min(TIMEOUT_S, left), max_bytes=limit)
        except ReadError:
            raise
        except TimeoutError:
            raise ReadError("TIMEOUT", "the site did not answer in time") from None
        except Exception as exc:  # noqa: BLE001 - whatever breaks in a transport is one unread source, not a crash
            raise ReadError("NETWORK_ERROR", type(exc).__name__) from None
        self._not_before[host] = self._clock() + self._pause.get(host, MIN_INTERVAL_S)
        if a.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
            raise ReadError("ENCODING_NOT_ALLOWED", "compressed although nothing compressed was asked for")
        if len(a.body) > limit:
            raise ReadError("TOO_LARGE", f"more than {limit} bytes")
        return a
