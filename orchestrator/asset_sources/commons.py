"""Wikimedia Commons search: a pure request builder and response parser over the injected assets Transport.

Everything parsed here is a CLAIM made on a Commons file page, never verification. A licence is passed on only when
the short name, the licence URL and (if present) the machine code all name the SAME unported Creative Commons
licence; anything missing, contradictory, non-free or carrying another restriction (trademark, personality rights)
leaves the licence blank, and the assets package then holds the candidate back (unknown is never permission).
"Public domain" statements have no licence text to capture, so those files are held for a person as well.

Commons supplies a sha1, the acquisition step wants a sha256: `expected_sha256` therefore stays empty and the supplied
sha1 is kept in `details`, where the resolver compares it with the downloaded file.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import unquote, urlencode, urlsplit

from assets.acquisition import DEFAULT_CONTENT_TYPES, AcquisitionPolicy, FetchError, Transport, fetch_to
from assets.evaluation import AssetRequest
from assets.models import Category, MediaType
from assets.providers import AssetCandidate, ProviderError, safe_fetch_url

NAME = "wikimedia-commons"
API_HOST = "commons.wikimedia.org"
FILE_HOST = "upload.wikimedia.org"
MAX_RESPONSE_BYTES = 4_000_000
MAX_RESULTS = 25
_FILETYPE = {MediaType.VIDEO: "video", MediaType.IMAGE: "bitmap", MediaType.AUDIO: "audio"}
_MIMES = {m: t - {"image/gif"} for m, t in DEFAULT_CONTENT_TYPES.items()}      # an animated gif is not a still
_META = ("LicenseShortName", "LicenseUrl", "License", "UsageTerms", "Artist", "Attribution", "AttributionRequired",
         "Credit", "ObjectName", "ImageDescription", "NonFree", "Restrictions")
# Seen live: "voir ci-dessous / see below" in the author field. A pointer or "own work" credits nobody.
_NO_AUTHOR = re.compile(r"^\W*(?:n/?a|n\.\s?a\.?)\W*$|\b(?:unknown|anonymous|unbekannt|nepoznat\w*|no author|not (?:provided|given|stated)|"
                        r"own work|eigenes werk|vlastito djelo|(?:see|voir|siehe|vidi)\s+(?:below|above|description|"
                        r"ci-dessous|unten|beschreibung|ispod|opis))\b", re.I)
_CC_PATH = re.compile(r"/(?:licenses/(by(?:-sa|-nd|-nc|-nc-sa|-nc-nd)?)/(\d\.\d)|publicdomain/(zero)/1\.0)"
                      r"(?:/|/deed(?:\.[A-Za-z-]+)?|/legalcode(?:\.[A-Za-z-]+)?)?")
_CC_NAME = re.compile(r"CC-(BY(?:-SA|-ND|-NC|-NC-SA|-NC-ND)?)-(\d\.\d)")


# ---- request --------------------------------------------------------------------------------------------------
def search_terms(request: AssetRequest) -> str:
    """Plain words only: no search operators, and nothing that looks like an address, link, path or long number.
    The project slug of the request is never used."""
    raw = " ".join(request.keywords) if request.keywords else request.description
    raw = "".join(c for c in raw if unicodedata.category(c) != "Cf")         # a hidden character must not split a word
    words = [w for w in raw.split() if not re.search(r"[@\\/]|\d{5,}|www\.", w)]
    text = re.sub(r"[^\w\s-]|_", " ", unicodedata.normalize("NFC", " ".join(words)))
    return " ".join(w.strip("-") for w in text.split() if w.strip("-"))[:120].strip()


def build_search_url(request: AssetRequest, media_type: MediaType, max_results: int) -> str:
    terms = search_terms(request)
    if not terms:
        raise ProviderError("NO_SEARCH_TERMS")
    params = {"action": "query", "format": "json", "formatversion": "2", "generator": "search", "gsrnamespace": "6",
              "gsrsearch": f"{terms} filetype:{_FILETYPE[media_type]}",
              "gsrlimit": str(max(1, min(int(max_results), MAX_RESULTS))),
              "prop": "imageinfo", "iiprop": "url|size|mime|sha1|extmetadata", "iiextmetadatalanguage": "en",
              "iiextmetadatafilter": "|".join(_META)}
    return f"https://{API_HOST}/w/api.php?{urlencode(params)}"


# ---- text and licence ------------------------------------------------------------------------------------------
class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.parts.append(" " if tag in ("br", "p", "div", "li", "td", "tr") else "")

    def handle_endtag(self, tag):
        self.skip = max(0, self.skip - (tag in ("script", "style")))

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(value: Any, limit: int = 1000) -> str:
    """Visible text of a metadata value: tags, scripts and control characters removed, one line, capped."""
    if not isinstance(value, str):
        return ""
    p = _Text()
    try:
        p.feed(value[:20_000])
        p.close()
    except (AssertionError, ValueError):                 # broken markup: no text rather than half of it
        return ""
    text = "".join(c if not unicodedata.category(c).startswith("C") else " " if c in "\n\t\r" else ""
                   for c in "".join(p.parts))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _from_name(name: str) -> str:
    n = re.sub(r"[\s_]+", "-", name.strip().upper())
    if n in ("CC0", "CC0-1.0", "CC-ZERO"):
        return "CC0-1.0"
    m = _CC_NAME.fullmatch(n)
    return f"CC-{m[1]}-{m[2]}" if m else ""


def _from_url(url: str) -> str:
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower()
    except ValueError:
        return ""
    m = _CC_PATH.fullmatch(u.path)
    if u.scheme not in ("http", "https") or host not in ("creativecommons.org", "www.creativecommons.org") or not m:
        return ""
    return "CC0-1.0" if m[3] else f"CC-{m[1].upper()}-{m[2]}"


def _from_usage_terms(text: str) -> str:
    """The licence a written-out name stands for ("Creative Commons Attribution-Share Alike 4.0")."""
    t = re.sub(r"[^a-z0-9.]", "", text.lower())
    if re.fullmatch(r"(?:creativecommonszero|cc0)(?:1\.0)?(?:universal)?(?:publicdomaindedication)?(?:licen[sc]e)?", t):
        return "CC0-1.0"
    m = re.fullmatch(r"(?:creativecommons)?attribution(noncommercial)?(sharealike|noderiv(?:ative)?s?)?(\d\.\d)"
                     r"(?:generic|unported|international)?(?:licen[sc]e)?", t)
    if not m:
        return _from_name(text)
    return "CC-BY" + ("-NC" if m[1] else "") + ("" if not m[2] else "-SA" if m[2] == "sharealike" else "-ND") + "-" + m[3]


def licence_text_url(name: str) -> str:
    """The canonical legal page of a licence name produced by this module."""
    if name == "CC0-1.0":
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    code, _, version = name.removeprefix("CC-").rpartition("-")
    return f"https://creativecommons.org/licenses/{code.lower()}/{version}/"


def read_licence(meta: dict[str, str]) -> tuple[str, str]:
    """(licence name, "") when every supplied field agrees, otherwise ("", why it is not usable)."""
    short, url, code = meta.get("LicenseShortName", ""), meta.get("LicenseUrl", ""), meta.get("License", "")
    if meta.get("NonFree", "").strip().lower() not in ("", "false", "0", "no"):
        return "", "marked as non-free"
    if meta.get("Restrictions", "").strip():
        return "", f"other restrictions apply: {meta['Restrictions'][:80]}"
    if not short and not url and not code:
        return "", "no licence data"
    a, b = _from_name(short), _from_url(url)
    if not a:
        return "", f"licence name {short[:60]!r} is missing or is not an unported Creative Commons licence"
    if not b:
        return "", "licence URL is missing or is not the page of an unported Creative Commons licence"
    if a != b or (code and _from_name(code) != a):
        return "", "licence fields contradict each other"
    if meta.get("UsageTerms", "").strip() and _from_usage_terms(meta["UsageTerms"]) != a:
        return "", f"usage terms do not state the same licence: {meta['UsageTerms'][:80]!r}"
    return a, ""


# ---- response --------------------------------------------------------------------------------------------------
def _int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def parse_search_response(body: bytes, media_type: MediaType,
                          category: Category) -> tuple[list[AssetCandidate], dict[str, dict], list[str]]:
    """(candidates, details by external_id, problems). A malformed page is reported and skipped, never raised."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ProviderError("BAD_RESPONSE: not valid JSON") from None
    if not isinstance(data, dict):
        raise ProviderError("BAD_RESPONSE: not an object")
    if "error" in data:
        err = data["error"] if isinstance(data["error"], dict) else {}
        raise ProviderError(f"API_ERROR: {html_text(err.get('code'), 60) or 'unknown'}: {html_text(err.get('info'), 160)}")
    if "query" not in data:
        return [], {}, []                                                    # how the API says "no hits"
    pages = data["query"].get("pages") if isinstance(data["query"], dict) else None
    if not isinstance(pages, list):
        raise ProviderError("BAD_RESPONSE: no list of pages")
    out, details, problems = [], {}, []
    order = [p for p in pages if isinstance(p, dict)]
    order.sort(key=lambda p: p["index"] if _int(p.get("index")) is not None else 10**9)
    for n, page in enumerate(order[:MAX_RESULTS]):
        info = page.get("imageinfo")
        info = info[0] if isinstance(info, list) and info and isinstance(info[0], dict) else {}
        pageid, title = _int(page.get("pageid")), html_text(page.get("title"), 300).removeprefix("File:")
        url, page_url, mime = info.get("url"), info.get("descriptionurl"), info.get("mime")
        if not pageid or not title or not isinstance(mime, str):
            problems.append(f"result {n}: incomplete entry skipped")
            continue
        if mime not in _MIMES[media_type]:
            problems.append(f"result {n}: file type {html_text(mime, 40)!r} is not supported")
            continue
        if not safe_fetch_url(url) or urlsplit(url).hostname != FILE_HOST:
            problems.append(f"result {n}: file URL is not on {FILE_HOST}")
            continue
        if not safe_fetch_url(page_url) or urlsplit(page_url).hostname != API_HOST:
            problems.append(f"result {n}: no source page on {API_HOST}")
            continue
        raw = info.get("extmetadata") if isinstance(info.get("extmetadata"), dict) else {}
        meta = {k: html_text(raw[k].get("value")) for k in _META if isinstance(raw.get(k), dict)}
        licence, why = read_licence(meta)
        author = meta.get("Attribution") or meta.get("Artist", "")
        if len(author) > 300 or _NO_AUTHOR.search(author):
            author = ""                                                      # nobody to credit: CC BY is then held
        page_url = page_url if len(page_url) <= 400 else f"https://{API_HOST}/?curid={pageid}"
        credit = ""
        if licence and author:
            stem = title.rsplit(".", 1)[0]
            credit = f"\"{stem}\" by {author}, {meta['LicenseShortName']} ({licence_text_url(licence)}), " \
                     f"via Wikimedia Commons: {unquote(page_url)}"
        sha1 = info.get("sha1") if re.fullmatch(r"[0-9a-f]{40}", str(info.get("sha1"))) else ""
        ext_id = str(pageid)
        duration = info.get("duration")
        details[ext_id] = {
            "author": author, "licence_short_name": meta.get("LicenseShortName", ""),
            "licence_url": meta.get("LicenseUrl", ""), "usage_terms": meta.get("UsageTerms", ""),
            "credit": meta.get("Credit", ""), "licence_problem": why, "mime": mime, "sha1": sha1,
            "size": _int(info.get("size")), "width": _int(info.get("width")), "height": _int(info.get("height")),
            "duration_s": float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None}
        out.append(AssetCandidate(
            provider=NAME, external_id=ext_id, title=title, category=category, media_type=media_type,
            source_url=page_url, creator=author, claimed_license_name=licence,
            claimed_license_url=licence_text_url(licence) if licence else "", claimed_attribution_text=credit,
            download_url=url, license_text_url=licence_text_url(licence) if licence else "",
            notes=f"Commons file page {pageid}; sha1 as supplied {sha1 or 'none'}" + (f"; not usable: {why}" if why else "")))
    return out, details, problems


class WikimediaCommonsProvider:
    """AssetSearchProvider over the injected transport. It only searches; acquisition downloads."""
    name = NAME
    file_hosts = frozenset({FILE_HOST})

    def __init__(self, transport: Transport, policy: Optional[AcquisitionPolicy] = None):
        self.transport, self.policy = transport, policy or AcquisitionPolicy()
        self.details: dict[str, dict] = {}              # external_id -> metadata AssetCandidate has no field for
        self.last_problems: list[str] = []

    def search(self, request: AssetRequest, max_results: int = 10) -> list[AssetCandidate]:
        wanted = request.media_types or [MediaType.IMAGE]
        out: list[AssetCandidate] = []
        self.last_problems = []
        for mt in [m for m in (MediaType.VIDEO, MediaType.IMAGE, MediaType.AUDIO) if m in wanted]:
            category = {MediaType.VIDEO: Category.BROLL, MediaType.IMAGE: Category.IMAGE}.get(
                mt, Category.MUSIC if Category.MUSIC in request.categories else Category.SFX)
            buf = io.BytesIO()
            try:
                fetch_to(self.transport, build_search_url(request, mt, max_results), hosts=[API_HOST],
                         max_bytes=MAX_RESPONSE_BYTES, timeout_s=self.policy.timeout_s,
                         accept=("application/json",), sink=buf)
            except FetchError as e:
                raise ProviderError(e.code) from None
            cands, details, problems = parse_search_response(buf.getvalue(), mt, category)
            out += cands[:max_results]
            self.details.update(details)
            self.last_problems += problems
        return out
