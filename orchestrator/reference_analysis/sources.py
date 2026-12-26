"""Where references come from. Every number keeps the name of who stated it and what it counts.

- PeerTube: search through the public index Sepia Search, details and file from the server of the video itself. Creators
  choose the licence and whether the file may be downloaded; only then is a video measured.
- kworb.net: charts of music videos on YouTube. A place on a chart, nothing about how a video is edited.
- YouTube oEmbed: title and channel of a video. YouTube states no views there, and its pages are closed to programs.

A reference is never more than looked at: nothing here puts a file into the asset library.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from asset_sources.transport import HttpsTransport
from assets.acquisition import FetchError, fetch_to
from source_reading.web import ReadError, Web, check_url

INDEX = "https://sepiasearch.org/api/v1/search/videos"
JSON = ("application/json",)
MAX_FILE = 400_000_000
# PeerTube's own numbers for the licences that allow a copy to be made and studied. "Unknown" (none) is not one of them.
# Number and label must say the same. The servers state no version of the licence, so none is recorded.
LICENCES = {1: ("CC-BY", r"attribution|cc by( \d\.\d)?"), 2: ("CC-BY-SA", r"attribution - share ?alike|cc by-sa( \d\.\d)?"),
            7: ("PUBLIC-DOMAIN", r"public domain( dedication)?|cc0( \d\.\d)?")}
CHARTS = {"https://kworb.net/youtube/": "views on YouTube in the last 24 hours, as counted by kworb.net (music videos only)",
          "https://kworb.net/youtube/trending.html": "the column headed \"#\" of the worldwide trending list of kworb.net; taken to be the number of countries, which the page does not say"}
_YT = re.compile(r"[A-Za-z0-9_-]{11}")


class SourceError(ValueError):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def reference_id(url: str) -> str:
    return "ref-" + hashlib.sha256(url.encode()).hexdigest()[:12]


def _json(web: Web, url: str):
    try:
        return json.loads(web.page(url, types=JSON).body)
    except (ReadError, ValueError) as e:
        raise SourceError(f"{urlsplit(url).hostname}: {e}") from None


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _count(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _text(v, limit: int = 200) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in v).split())[:limit] if isinstance(v, str) else ""


def _link(v) -> str | None:
    try:
        return check_url(v)
    except ReadError:
        return None


def _day(v) -> str | None:
    return v[:10] if isinstance(v, str) and re.match(r"\d{4}-\d\d-\d\d", v) else None


def _base(url: str, platform: str) -> dict:
    return {"schema": "reference/1", "id": reference_id(url), "url": url, "platform": platform, "retrieved": now(), "title": "", "creator": "",
            "creator_url": None, "published": None, "duration_s": None, "popularity": [], "topic": {},
            "licence": {"id": None, "stated": None, "stated_by": None}, "measured": None, "findings": [], "observations": [],
            "identified_assets": [], "limits": []}


def search_peertube(web: Web, words: str, *, count: int = 10, max_minutes: int = 20) -> list[dict]:
    """Openly licensed videos about `words`, most views first. Views are those of the video's own server only."""
    q = [("search", words), ("count", str(count)), ("sort", "-views"), ("durationMax", str(max_minutes * 60))] + [("licenceOneOf", str(i)) for i in LICENCES]
    answer = _json(web, f"{INDEX}?{urlencode(q)}")
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, list):
        raise SourceError("the index answered in another form than expected")
    return [r for v in data if isinstance(v, dict) and (r := _peertube(v))]


def _peertube(v: dict) -> dict | None:
    try:
        url = check_url(v.get("url"))
    except ReadError:
        return None
    r = _base(url, "PeerTube")
    host = urlsplit(url).hostname
    channel, account, lic = (v[k] if isinstance(v.get(k), dict) else {} for k in ("channel", "account", "licence"))
    r.update(title=_text(v.get("name")), creator=_text(channel.get("displayName")) or _text(account.get("displayName")), creator_url=_link(channel.get("url")),
             published=_day(v.get("originallyPublishedAt")) or _day(v.get("publishedAt")), duration_s=_count(v.get("duration")))
    for key in ("views", "likes"):
        if _count(v.get(key)) is not None:
            r["popularity"].append({"metric": key, "value": v[key], "stated_by": host, "url": url, "retrieved": r["retrieved"],
                                    "meaning": f"{key} on this PeerTube server only; the same video may have many more elsewhere"})
    label, known = _text(lic.get("label")), LICENCES.get(lic["id"]) if isinstance(lic.get("id"), int) else None
    r["licence"] = {"id": known[0] if known and re.fullmatch(known[1], label, re.I) else None, "stated": label or None,
                    "stated_by": f"the uploader, on {host}"}
    return r


def peertube_video(web: Web, url: str) -> tuple[dict, dict | None]:
    """(reference, file) from the video's own server. `file` is None, with the reason in `limits`, when it may not be downloaded."""
    p = urlsplit(url)
    m = re.fullmatch(r"/(?:w|videos/watch)/([A-Za-z0-9-]{10,40})", p.path)
    if p.scheme != "https" or not m:
        raise SourceError("not the address of a PeerTube video")
    v = _json(web, f"https://{p.hostname}/api/v1/videos/{m[1]}")
    r = _peertube(v) if isinstance(v, dict) else None
    if not r or urlsplit(r["url"]).hostname != p.hostname:
        raise SourceError("the video belongs to another server: use the address there")
    if not r["licence"]["id"]:
        r["limits"].append(f"Not measured: the licence is {r['licence']['stated'] or 'not stated'}, which does not allow a copy for study.")
        return r, None
    if v.get("downloadEnabled") is not True:
        r["limits"].append("Not measured: the creator has switched downloads off.")
        return r, None
    lists = [v.get("files"), *(s.get("files") for s in _list(v.get("streamingPlaylists")) if isinstance(s, dict))]
    files = [f for x in lists for f in _list(x) if isinstance(f, dict) and _count(f.get("size")) and f.get("hasVideo", True) and f.get("hasAudio", True)
             and _link(f.get("fileDownloadUrl")) and isinstance(f.get("resolution"), dict) and (_count(f["resolution"].get("id")) or 0) >= 240]
    if not files:
        r["limits"].append("Not measured: the server offers no file with picture and sound.")
        return r, None
    f = min(files, key=lambda f: (f["resolution"]["id"], f["size"]))                 # the smallest is enough to measure
    urls = [u for u in (_link(f["fileDownloadUrl"]), _link(f.get("fileUrl"))) if u]
    return r, {"urls": urls, "size": f["size"], "height": f["resolution"]["id"]}


def download(web: Web, reference: dict, file: dict, folder: Path, *, transport=None) -> dict:
    """The file, into `folder`, from the addresses that the video's own server gives for it (its own, or its storage), and only
    where robots.txt has no objection. A redirect to anywhere else is not followed."""
    if not reference["licence"]["id"]:
        raise SourceError("no licence that allows a copy")
    if file["size"] > MAX_FILE:
        raise SourceError("the file is too large")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{reference['id']}.mp4"
    part = path.with_suffix(".part")
    problems = []
    for url in file["urls"]:
        host = urlsplit(url).hostname
        try:
            web._ask_robots(url)
            with part.open("wb") as out:
                got = fetch_to(transport or HttpsTransport((host,), max_requests=1), url, hosts=(host,), max_bytes=min(MAX_FILE, file["size"] + 1_000_000),
                               timeout_s=60, accept=("video/mp4", "application/octet-stream"), sink=out)
            part.replace(path)
            return {"path": str(path), "sha256": got.sha256, "bytes": got.size, "height": file["height"], "from": url}
        except (ReadError, FetchError) as e:
            problems.append(f"{host}: {e}")
        finally:
            part.unlink(missing_ok=True)
    raise SourceError("the file could not be loaded: " + "; ".join(problems))


class _Rows(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows, self._cell = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append({"cells": [], "video": None})
        elif tag == "td" and self.rows:
            self._cell = ""
        elif tag == "a" and self._cell is not None:
            m = re.search(r"video/([A-Za-z0-9_-]{11})\.html$", dict(attrs).get("href") or "")
            self.rows[-1]["video"] = m[1] if m else None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell += data

    def handle_endtag(self, tag):
        if tag == "td" and self._cell is not None:
            self.rows[-1]["cells"].append(" ".join(self._cell.split()))
            self._cell = None


def chart(web: Web, url: str = "https://kworb.net/youtube/", *, count: int = 10) -> list[dict]:
    """The first places of a kworb chart. These are music videos; the chart says how much they are watched, not why."""
    if url not in CHARTS:
        raise SourceError("not a chart this program knows")
    try:
        page = web.page(url)
    except ReadError as e:
        raise SourceError(str(e)) from None
    p = _Rows()
    p.feed(page.body.decode("utf-8", "replace"))
    out = []
    for row in p.rows:
        c = row["cells"]
        if not row["video"] or len(c) < 4 or not c[0].isdigit() or not c[3].replace(",", "").isdigit():
            continue
        r = _base(f"https://www.youtube.com/watch?v={row['video']}", "YouTube")
        r["title"] = _text(c[2])
        r["popularity"] = [{"metric": m, "value": v, "stated_by": "kworb.net", "url": url, "retrieved": r["retrieved"], "meaning": t}
                           for m, v, t in (("chart place", int(c[0]), "place on this chart at the time of reading"), ("chart count", int(c[3].replace(",", "")), CHARTS[url]))]
        r["limits"] = ["Not measured: YouTube videos may not be downloaded."]
        out.append(r)
        if len(out) >= count:
            break
    if not out:
        raise SourceError("the chart has another form than expected; nothing was read")
    return out


def youtube_video(web: Web, url: str) -> dict:
    """A YouTube video that a person wants to describe. Only its title and channel are read; it is never downloaded or measured."""
    m = re.fullmatch(r"https://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})(?:[?&#]\S*)?", url.strip())
    if not m:
        raise SourceError("not the address of a YouTube video")
    r = _base(f"https://www.youtube.com/watch?v={m[1]}", "YouTube")
    youtube_identity(web, r)
    r["limits"].append("Not measured: YouTube videos may not be downloaded. Views and date are not known here; YouTube states them to programs only with a key.")
    return r


def youtube_identity(web: Web, reference: dict) -> dict:
    """Title and channel as YouTube itself states them."""
    video = reference["url"].rsplit("=", 1)[-1]
    if not _YT.fullmatch(video):
        raise SourceError("not a YouTube video")
    d = _json(web, "https://www.youtube.com/oembed?format=json&url=" + quote(f"https://www.youtube.com/watch?v={video}", safe=""))
    if not isinstance(d, dict):
        raise SourceError("YouTube answered in another form than expected")
    reference.update(title=_text(d.get("title")) or reference["title"], creator=_text(d.get("author_name")), creator_url=_link(d.get("author_url")))
    return reference
