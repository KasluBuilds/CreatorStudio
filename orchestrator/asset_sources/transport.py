"""The only network code of this package: an https GET that implements assets.acquisition.Transport.

It is created by the CLI (or by the pipeline) and passed in; nothing here runs on import. On top of the checks the
acquisition step makes, it refuses every host that is not on its own list, follows no redirects (a redirect comes
back as its 3xx status, which the caller treats as a failure), sends no cookies, credentials or referrer, names a
generic client, and stops after `max_requests`.
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request

from assets.acquisition import TransportRequest, TransportResponse, check_url

CLIENT = "asset-search-client/1.0"
DEFAULT_HOSTS = ("commons.wikimedia.org", "upload.wikimedia.org", "creativecommons.org")
CHUNK = 1 << 16


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                     # urllib then raises HTTPError with the 3xx status


class HttpsTransport:
    def __init__(self, hosts=DEFAULT_HOSTS, *, max_requests: int = 60, opener=None, clock=time.monotonic):
        self.hosts, self.max_requests, self.clock = tuple(hosts), max_requests, clock
        self.log: list[tuple[str, int]] = []            # (host, status) per request; never the full URL
        self._opener = opener or urllib.request.build_opener(_NoRedirect)

    def fetch(self, request: TransportRequest) -> TransportResponse:
        host = check_url(request.url, self.hosts)       # raises FetchError; the caller contains it
        if len(self.log) >= self.max_requests:
            raise RuntimeError(f"request budget of {self.max_requests} is used up")
        headers = {"User-Agent": CLIENT}
        if request.accept:
            headers["Accept"] = ", ".join(request.accept)
        self.log.append((host, 0))
        try:
            resp = self._opener.open(urllib.request.Request(request.url, headers=headers), timeout=request.timeout_s)
        except urllib.error.HTTPError as e:
            e.close()
            self.log[-1] = (host, e.code)
            return TransportResponse(e.code, final_url=request.url)
        self.log[-1] = (host, resp.status)
        length = resp.headers.get("Content-Length")
        return TransportResponse(resp.status, resp.headers.get("Content-Type", ""),
                                 int(length) if length and length.isdigit() else None, request.url,
                                 self._chunks(resp, request))

    def _chunks(self, resp, request: TransportRequest):
        """`timeout_s` limits every single read; the whole transfer gets ten times that, so a trickling server ends."""
        deadline = self.clock() + 10 * request.timeout_s
        with resp:
            while chunk := resp.read(CHUNK):
                if self.clock() > deadline:
                    raise TimeoutError("transfer took too long")
                yield chunk
