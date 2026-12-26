"""The list of sources: `sources.json` beside this file, and the user's own feeds from a file with the same fields."""
from __future__ import annotations

import json
import re
from pathlib import Path

from source_reading.web import ReadError, check_url

HERE = Path(__file__).with_name("sources.json")
ACCESS = {"public": "", "key needed": "not_configured", "forbidden by robots.txt": "forbidden"}        # -> the state of a source that is never asked
KINDS = ("article", "search_trend", "discussion", "article_views", "paper")
RELIABILITY = ("primary", "publisher", "aggregator", "community")
MIN_INTERVAL_S = 600                                             # nobody's feed is asked more often than this
_TEXT = {"id": None, "name": None, "adapter": None, "address": None, "kind": None, "reliability": None, "language": None, "region": None, "category": None,
         "access": None, "gives": "", "update_every": "", "limits": "", "on_failure": "", "why": ""}            # None: must be stated
_FIELDS = {*_TEXT, "min_interval_s", "enabled", "tested"}


class RegistryError(ValueError):
    """A source record that cannot be used."""


def _check(r: object, where: str, own: bool) -> dict:
    if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", r["id"]):
        raise RegistryError(f"{where}: a source needs an id of small letters, digits and hyphens")
    name = f"{where}, {r['id']}"
    if set(r) - _FIELDS:
        raise RegistryError(f"{name}: unknown fields: {', '.join(sorted(set(r) - _FIELDS))}")
    r = {**{k: v for k, v in _TEXT.items() if v is not None}, "min_interval_s": 3600, "enabled": True, "tested": None, **r}
    missing = [k for k in _TEXT if not isinstance(r.get(k), str)]
    if missing:
        raise RegistryError(f"{name}: these fields are needed as text: {', '.join(missing)}")
    for field, allowed in (("access", ACCESS), ("kind", KINDS), ("reliability", RELIABILITY), ("language", ("hr", "en", "")), ("region", ("HR", "BA", "RS", "GB", "US", ""))):
        if r[field] not in allowed:
            raise RegistryError(f"{name}: {field} is one of {', '.join(repr(x) for x in allowed)}")
    seconds = r["min_interval_s"]
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not MIN_INTERVAL_S <= seconds <= 30 * 86400:
        raise RegistryError(f"{name}: min_interval_s is a number of at least {MIN_INTERVAL_S}")
    if not isinstance(r["enabled"], bool) or not (r["tested"] is None or isinstance(r["tested"], dict)):
        raise RegistryError(f"{name}: enabled is true or false, tested is null or an object")
    if not r["name"].strip() or own and r["adapter"] not in ("feed", "google_trends") or r["adapter"] not in ("feed", "google_trends", "wikipedia_views", "none"):
        raise RegistryError(f"{name}: a name is needed, and the adapter of an own source is feed or google_trends")
    if (r["adapter"] == "none") != bool(ACCESS[r["access"]]):
        raise RegistryError(f"{name}: a source that is not public has the adapter none")
    if r["adapter"] in ("feed", "google_trends"):
        try:
            r["address"] = check_url(r["address"])
        except ReadError as exc:
            raise RegistryError(f"{name}: the address cannot be used: {exc.message}") from None
    return r


def _read(path: Path, own: bool) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise RegistryError(f"{path.name}: cannot be read as JSON ({type(exc).__name__})") from None
    if not isinstance(data, list):
        raise RegistryError(f"{path.name}: a list of sources is needed")
    return [_check(r, path.name, own) for r in data]


def load_sources(own_feeds: str | Path | None = None) -> list[dict]:
    """All registered sources, the user's own ones last. RegistryError names what is wrong."""
    out = _read(HERE, False) + (_read(Path(own_feeds), True) if own_feeds else [])
    ids = [r["id"] for r in out]
    twice = sorted({x for x in ids if ids.count(x) > 1})
    if twice:
        raise RegistryError(f"the same id twice: {', '.join(twice)}")
    return out
