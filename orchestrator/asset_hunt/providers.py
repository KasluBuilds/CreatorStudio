"""Two public catalogues, asked through their documented interfaces: the Internet Archive and the category pages of Wikimedia
Commons (its text search is often overloaded; asset_sources.commons uses that one).

What they say about rights is a claim of the person who uploaded the file. A candidate gets a licence name only if the statement
is a complete Creative Commons address and a maker is named; without a maker nobody can have given the permission.
"""
from __future__ import annotations

import io
import json
import re
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from asset_sources import commons
from asset_sources.transport import HttpsTransport
from assets.acquisition import DEFAULT_CONTENT_TYPES, FetchError, fetch_to
from assets.evaluation import AssetRequest
from assets.models import Category, MediaType
from assets.providers import AssetCandidate, ProviderError, safe_fetch_url

MAX_BYTES = 50_000_000
CATEGORY = {"image": Category.IMAGE, "video": Category.BROLL, "gif": Category.GRAPHIC, "sfx": Category.SFX, "music": Category.MUSIC, "graphic": Category.GRAPHIC}
MEDIA = {"image": MediaType.IMAGE, "video": MediaType.VIDEO, "gif": MediaType.IMAGE, "sfx": MediaType.AUDIO, "music": MediaType.AUDIO, "graphic": MediaType.IMAGE}
_ENDINGS = {"image": (".jpg", ".jpeg", ".png", ".webp"), "graphic": (".png", ".jpg", ".jpeg", ".webp"), "gif": (".gif",), "video": (".mp4", ".webm"),
            "sfx": (".wav", ".flac", ".mp3", ".ogg"), "music": (".flac", ".mp3", ".ogg", ".wav")}
_MIMES = {k: ({"image/gif"} if k == "gif" else DEFAULT_CONTENT_TYPES[m] - {"image/gif"}) for k, m in MEDIA.items()}
_LICENCES = ("licenses/by/3.0", "licenses/by/4.0", "publicdomain/zero/1.0")
_NODE = re.compile(r"[a-z]{2}\d{3,8}\.[a-z]{2}\.archive\.org")
_STATEMENTS = ("rights", "copyright", "possible-copyright-status", "licensetype", "license", "usage", "accessrights", "description")
_AGAINST = re.compile(r"all\s+rights\s+reserved|sva\s+prava\s+(?:pridržana|zadržana)|(?<!not_)(?<!not )(?<!no )\bin[ _]copyright|under\s+copyright|copyrighted\s+(?:material|work)|"
                      r"rightsstatements\.org/\S*/InC|without\s+(?:\w+\s+){0,2}permission|share-?\s?alike|\bby[- ]sa\b|non-?\s?commercial|\bby-n[cd]\b|no\s?-?deriv|personal\s+use\s+only|not\s+for\s+commercial", re.I)


MALFORMED = (TypeError, KeyError, AttributeError, ValueError, IndexError)     # an answer of a shape nobody foresaw


class Transport(HttpsTransport):
    """The https GET of asset_sources; the Archive's file servers are added when its own answer names them."""

    def __init__(self, max_requests: int = 60) -> None:
        super().__init__(max_requests=max_requests)
        self.hosts = {"archive.org", "commons.wikimedia.org", "upload.wikimedia.org", "creativecommons.org"}


def _json(transport, url: str, host: str) -> dict:
    buf = io.BytesIO()
    try:
        fetch_to(transport, url, hosts=[host], max_bytes=4_000_000, timeout_s=30.0, accept=("application/json",), sink=buf)
        data = json.loads(buf.getvalue())
    except FetchError as e:
        raise ProviderError(e.code) from None
    except (ValueError, RecursionError):
        raise ProviderError("BAD_RESPONSE: not valid JSON") from None
    if not isinstance(data, dict):
        raise ProviderError("BAD_RESPONSE: not an object")
    if data.get("error"):
        e = data["error"]
        raise ProviderError(f"API_ERROR: {commons.html_text(e.get('code') if isinstance(e, dict) else e, 60)}")
    return data


def _one(v: Any) -> str:
    return commons.html_text(v[0] if isinstance(v, list) and v else v, 300)


def _every(v: Any) -> list[str]:
    return [commons.html_text(x, 5000) for x in (v if isinstance(v, list) else [v]) if x]


def _plain(phrase: str) -> str:
    return " ".join(re.sub(r"[^\w\s-]|_", " ", phrase).split())[:80]


class ArchiveProvider:
    """archive.org: advancedsearch.php, then the metadata of the best results. `kind` is one of CATEGORY."""
    name = "internet-archive"
    TYPES = {"image": "image", "graphic": "image", "gif": "image", "video": "movies", "sfx": "audio", "music": "audio"}

    def __init__(self, transport, kind: str, hosts: set) -> None:
        self.transport, self.kind, self.hosts, self.problems = transport, kind, hosts, []

    def search(self, request: AssetRequest, max_results: int = 10) -> list[AssetCandidate]:
        phrases = [p for p in map(_plain, request.keywords) if p]
        if not phrases:
            raise ProviderError("NO_SEARCH_TERMS")
        words = " OR ".join("(" + " AND ".join(f'"{w}"' for w in p.split()) + ")" for p in phrases[:4])
        licence = " OR ".join(f'licenseurl:"{h}://creativecommons.org/{x}/"' for h in ("http", "https") for x in _LICENCES)
        fields = [("fl[]", x) for x in ("identifier", "title", "creator", "licenseurl", "subject")]
        q = [("q", f"({words}) AND mediatype:{self.TYPES[self.kind]} AND ({licence})"), ("rows", str(max_results)), ("output", "json"), ("sort[]", "downloads desc"), *fields]
        answer = _json(self.transport, f"https://archive.org/advancedsearch.php?{urlencode(q)}", "archive.org").get("response")
        out = []
        for d in (answer.get("docs") if isinstance(answer, dict) else None) or []:
            if isinstance(d, dict) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", str(d.get("identifier"))):
                try:
                    out.append(self._item(d["identifier"]))
                except (ProviderError, *MALFORMED) as e:
                    self.problems.append(f"{d['identifier']}: {type(e).__name__}: {e}"[:200])
        return [c for c in out if c]

    def _item(self, ident: str) -> AssetCandidate | None:
        d = _json(self.transport, f"https://archive.org/metadata/{ident}", "archive.org")
        m = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
        title, maker = _one(m.get("title")) or ident, _one(m.get("creator"))
        page = f"https://archive.org/details/{ident}"
        named = {commons._from_url(x) for x in _every(m.get("licenseurl"))}
        lic = named.pop() if len(named) == 1 else ""
        against = next((hit[0] for k in _STATEMENTS for x in _every(m.get(k)) if (hit := _AGAINST.search(x))), "")
        why = "several licences are named" if named and not lic else f'the page also says "{commons.html_text(against, 60)}"' if against else ""
        if why:
            pass
        elif ident.startswith("youtube-") or any(re.search(r"youtu\.?be", x, re.I) for k in ("originalurl", "source") for x in _every(m.get(k))):
            why = "a copy from YouTube: the licence was set by the person who copied it"
        elif not maker or commons._NO_AUTHOR.search(maker):
            why = "no maker is named, so nobody can have given the licence"
        if why:
            lic = ""
        f = self._file(d.get("files"))
        node, folder = str(d.get("d1") or d.get("server")), str(d.get("dir"))
        url = ""
        if f and _NODE.fullmatch(node) and re.fullmatch(r"/\d+/items/[A-Za-z0-9._-]+", folder):
            url = f"https://{node}{folder}/{quote(f['name'])}"
            self.hosts.add(node)
        elif not why:
            why = "no original file of a usable kind and size"
        subject = m.get("subject")
        tags = [commons.html_text(t, 60) for t in (subject if isinstance(subject, list) else str(subject or "").split(";"))][:30]
        credit = f'"{title}" by {maker}, {lic} ({commons.licence_text_url(lic)}), via Internet Archive: {page}' if lic else ""
        return AssetCandidate(provider=self.name, external_id=ident, title=title, category=CATEGORY[self.kind], media_type=MEDIA[self.kind], source_url=page, creator=maker,
                              tags=[t for t in tags if t], claimed_license_name=lic, claimed_license_url=commons.licence_text_url(lic) if lic else "", claimed_attribution_text=credit,
                              download_url=url, license_text_url=commons.licence_text_url(lic) if lic else "", notes=why)

    def _file(self, files: Any) -> dict | None:
        """The first original file that fits; a copy made by the Archive only if no original does."""
        good = []
        for f in files if isinstance(files, list) else []:
            name, size = (f.get("name"), str(f.get("size"))) if isinstance(f, dict) else (None, "")
            if isinstance(name, str) and name.lower().endswith(_ENDINGS[self.kind]) and "thumb" not in name.lower() and size.isdigit() and 0 < int(size) <= MAX_BYTES:
                good.append((f.get("source") != "original", len(good), f))
        return min(good, key=lambda g: g[:2])[2] if good else None


class CommonsCategoryProvider:
    """Files of Commons categories whose name starts with one of the phrases ("Time-lapse videos")."""
    name = "wikimedia-commons-category"
    API = f"https://{commons.API_HOST}/w/api.php?"

    def __init__(self, transport, kind: str) -> None:
        self.transport, self.kind, self.problems = transport, kind, []

    def _ask(self, **params) -> dict:
        d = _json(self.transport, self.API + urlencode({"action": "query", "format": "json", "formatversion": "2", **params}), commons.API_HOST).get("query")
        return d if isinstance(d, dict) else {}

    def search(self, request: AssetRequest, max_results: int = 10) -> list[AssetCandidate]:
        out: dict[str, AssetCandidate] = {}
        for phrase in [p for p in map(_plain, request.keywords) if p][:3]:
            cats = self._ask(list="allcategories", acprefix=phrase[0].upper() + phrase[1:], aclimit="20", acprop="size").get("allcategories") or []
            names = [c["category"] for c in cats if isinstance(c, dict) and isinstance(c.get("category"), str) and isinstance(c.get("files"), int) and c["files"] > 0]
            for name in names[:2]:
                pages = self._ask(generator="categorymembers", gcmtitle=f"Category:{name}", gcmtype="file", gcmlimit="50", prop="imageinfo", iiprop="url|size|mime|extmetadata",
                                  iiextmetadatalanguage="en", iiextmetadatafilter="|".join(commons._META)).get("pages") or []
                for p in pages:
                    c = self._candidate(p, name)
                    if c:
                        out.setdefault(c.external_id, c)
        good = sorted(out.values(), key=lambda c: (not c.claimed_license_name, c.external_id))
        return good[:max_results]

    def _candidate(self, page: Any, category: str) -> AssetCandidate | None:
        info = page.get("imageinfo") if isinstance(page, dict) else None
        info = info[0] if isinstance(info, list) and info and isinstance(info[0], dict) else {}
        url, source, size = info.get("url"), info.get("descriptionurl"), info.get("size")
        if info.get("mime") not in _MIMES[self.kind] or not isinstance(size, int) or not 0 < size <= MAX_BYTES or not isinstance(page.get("pageid"), int):
            return None
        if not safe_fetch_url(url) or urlsplit(url).hostname != commons.FILE_HOST or not safe_fetch_url(source) or urlsplit(source).hostname != commons.API_HOST:
            return None
        raw = info.get("extmetadata") if isinstance(info.get("extmetadata"), dict) else {}
        meta = {k: commons.html_text(raw[k].get("value")) for k in commons._META if isinstance(raw.get(k), dict)}
        lic, why = commons.read_licence(meta)
        maker = meta.get("Attribution") or meta.get("Artist", "")
        if len(maker) > 300 or commons._NO_AUTHOR.search(maker):
            maker = ""
        if lic and not maker:
            lic, why = "", "no maker is named, so nobody can have given the licence"
        title = commons.html_text(page.get("title"), 300).removeprefix("File:")
        text_url = commons.licence_text_url(lic) if lic else ""
        return AssetCandidate(provider=self.name, external_id=str(page["pageid"]), title=title, category=CATEGORY[self.kind], media_type=MEDIA[self.kind], source_url=source, creator=maker,
                              tags=[category], claimed_license_name=lic, claimed_license_url=text_url, download_url=url, license_text_url=text_url, notes=why,
                              claimed_attribution_text=f'"{title.rsplit(".", 1)[0]}" by {maker}, {lic} ({text_url}), via Wikimedia Commons: {source}' if lic else "")
