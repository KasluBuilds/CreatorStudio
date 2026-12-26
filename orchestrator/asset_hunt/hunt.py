"""One hunt: take an identified asset of a reference record, look for the exact work, then for an equivalent, then make a simple
original. Everything that happened is written into one record, also when nothing was found.

The reference video is never a source. A found file is only ever stored in quarantine; a person has to confirm its licence
(catalogue.approve) before anything may use it.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from asset_sources import graphics
from asset_sources.probe import probe
from asset_sources.problems import AssetSourceError
from assets.acquisition import AcquisitionContext, AcquisitionPolicy, classify, acquire
from assets.evaluation import AssetRequest
from assets.library import AssetLibrary
from assets.models import State
from assets.providers import AssetCandidate, ProviderError, sanitize_candidate

from . import originals
from .providers import CATEGORY, MALFORMED, MAX_BYTES, MEDIA, ArchiveProvider, CommonsCategoryProvider

SCHEMA = "asset-hunt/1"
GOOD = 0.6                       # part of the words of one phrase that title and tags must hold
_STOP = {"music", "song", "by", "the", "a", "of", "and", "from", "for", "in"}


class HuntError(ValueError):
    pass


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[^\W_]+", text.lower().replace("time-lapse", "timelapse").replace("time lapse", "timelapse")):
        if w not in _STOP:
            out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


def score(c: AssetCandidate, phrases: list[str]) -> float:
    have = _words(" ".join([c.title, *c.tags]))
    return max((len(w & have) / len(w) for w in map(_words, phrases) if w), default=0.0)


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _is_reference(c: AssetCandidate, reference: dict) -> bool:
    """Its address, or its maker and its title, also with words added or left out ("Ten tips (HD)")."""
    a, b = _words(c.title), _words(reference["title"])
    same = bool(a and b) and (a <= b or b <= a) and _words(c.creator) == _words(reference["creator"])
    return c.source_url.rstrip("/") == reference["url"].rstrip("/") or same


def hunt(reference: dict, asset_id: str, root: Path, transport, *, providers=None, today: str = "", tries: int = 3, text: str = "") -> dict:
    """`root`: the asset folder (library, hunts and generated files go below it). `text`: words for a title bar."""
    wish = next((a for a in reference.get("identified_assets", []) if a["id"] == asset_id), None)
    if not wish or wish["kind"] not in MEDIA:
        raise HuntError(f"{asset_id} is not an identified asset of this reference")
    if wish.get("reusable_from_reference") is not False:
        raise HuntError("the reference record is damaged: an asset may never come from the reference")
    root, kind, today = Path(root), wish["kind"], today or dt.date.today().isoformat()
    hosts: set = getattr(transport, "hosts", set())
    if providers is None:
        providers = [ArchiveProvider(transport, kind, hosts), CommonsCategoryProvider(transport, kind)]
    policy = AcquisitionPolicy(provider_hosts={"internet-archive": hosts, "wikimedia-commons-category": frozenset({"upload.wikimedia.org"})}, max_bytes=MAX_BYTES, timeout_s=60.0)
    context, library = AcquisitionContext(policy, today=today), AssetLibrary(root / "library")
    rec = {"schema": SCHEMA, "id": f"{reference['id']}-{asset_id}", "date": today, "reference": {k: reference[k] for k in ("id", "url", "title", "creator")},
           "asset": {k: wish[k] for k in ("id", "kind", "what", "at_s", "words", "known_as", "known_basis")}, "exact_work": None, "looked_at": [], "problems": [],
           "result": {"status": "not found", "reason": "no file with clear rights was found"}}
    exact = re.sub(r"(?i)^(?:music|song|picture|photo|video|sound)\s+by\s+", "", wish.get("known_as") or "").strip()
    rounds = [("exact work", [exact])] if exact else []
    rounds.append(("equivalent", wish["words"]))
    done = False
    for what, phrases in rounds:
        cands = []
        for p in providers:
            try:
                cands += p.search(AssetRequest(description="", keywords=phrases), 8)
            except (ProviderError, *MALFORMED) as e:
                rec["problems"].append(f"{p.name}: {e if isinstance(e, ProviderError) else 'an answer that cannot be read'}")
            rec["problems"] += [f"{p.name}: {x}" for x in getattr(p, "problems", [])]
            p.problems = []
        seen = []
        for c in map(sanitize_candidate, cands):
            s = max(score(c, phrases), 1.0 if what == "exact work" and _words(exact) <= _words(c.title + " " + c.creator) else 0.0)
            if what == "exact work" and s < 1.0:
                continue
            verdict = classify(c, context.use, today)
            row = {"round": what, "provider": c.provider, "title": c.title, "creator": c.creator, "source_url": c.source_url, "licence": c.claimed_license_name or None,
                   "match": round(s, 2), "decision": "", "why": c.notes}
            if _is_reference(c, reference):
                row.update(decision="refused", why="this is the reference video itself")
            elif verdict.outcome != "acquire":
                row.update(decision="refused", why="; ".join(filter(None, [c.notes, ", ".join(verdict.reasons)])))
            elif s < GOOD:
                row.update(decision="passed over", why="title and tags do not match the wish")
            else:
                seen.append((s, c, row))
            rec["looked_at"].append(row)
        for _, c, row in sorted(seen, key=lambda x: -x[0]):                # stable: the order of the source decides between equals
            if done or tries <= 0:
                row["decision"], row["why"] = "not needed", ""
                continue
            tries -= 1
            done = _take(c, row, rec, library, transport, context, what, wish, kind)
        if what == "exact work":
            rec["exact_work"] = "found with a usable licence" if done else f"not found with a usable licence: {exact}"
        if done:
            break
    if not done:
        _make(wish, kind, root, rec, text)
    path = root / "hunts" / f"{rec['id']}.json"
    rec["earlier"] = _earlier(path, rec)
    _write(path, rec)
    return rec


def _earlier(path: Path, rec: dict) -> list[dict]:
    """The files that earlier hunts for the same asset brought. They stay in the index; a record that cannot be read is set aside."""
    if not path.exists():
        return []
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        return [r for r in [old["result"], *old.get("earlier", [])] if r.get("asset_id") and r["asset_id"] != rec["result"].get("asset_id")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        os.replace(path, path.with_suffix(".damaged"))
        rec["problems"].append(f"the earlier record of this hunt could not be read and is kept as {path.stem}.damaged; files it named are still in the library, but not in the index")
        return []


def _take(c, row, rec, library, transport, context, what, wish, kind) -> bool:
    item = acquire(c, library, transport, context)
    if item.outcome not in ("acquired", "duplicate") or not item.asset_id:
        row.update(decision="failed", why=f"{item.outcome}: {item.detail or ', '.join(item.reasons)}")
        return False
    a = library.get(item.asset_id)
    if a.state is State.REJECTED:
        row.update(decision="refused", why=f"rejected earlier: {a.state_reason}")
        return False
    path = library.root / a.file_path if a.managed_copy else Path(a.file_path)
    try:
        m = probe(path)
        ok = m.has_audio if kind in ("sfx", "music") else m.has_video
        facts = {"width": m.width, "height": m.height, "duration_s": float(m.duration_s) if m.duration_s and kind not in ("image", "graphic") else None, "sound": m.has_audio}
    except AssetSourceError as e:
        ok, facts = False, {"problem": str(e)}
    if not ok:
        library.quarantine(a.asset_id, "the file cannot be read as " + kind)
        row.update(decision="failed", why="the file cannot be read as " + kind)
        return False
    row.update(decision="taken", why="")
    rec["result"] = {"status": "acquired, waiting for a person", "origin": "exact work" if what == "exact work" else "equivalent", "asset_id": a.asset_id, "path": a.file_path if a.managed_copy else str(path),
                     "file": unquote(urlsplit(c.download_url).path.rsplit("/", 1)[-1]), "sha256": a.checksum_sha256, "bytes": a.file_size, "source_url": a.source_url, "creator": a.creator, "licence": a.license_name, "licence_url": a.license_url,
                     "credit": a.attribution_text, "match": row["match"], "facts": facts, "reason": "the licence is a statement of the uploader; a named person has to confirm it"}
    return True


def _draw(path: Path, draw) -> None:
    """Draws the file, or keeps the one of an earlier hunt when it is exactly the same. Another file under this name is not touched."""
    if not path.exists():
        draw(path)
        return
    with tempfile.TemporaryDirectory() as tmp:
        draw(Path(tmp) / path.name)
        if (Path(tmp) / path.name).read_bytes() != path.read_bytes():
            raise AssetSourceError("OUTPUT_EXISTS", f"{path.name} exists with another content and is not overwritten")


def _make(wish, kind, root: Path, rec: dict, text: str) -> None:
    folder, name = root / "generated", originals.sound_for(wish["words"]) if kind == "sfx" else None
    try:
        if name:
            path = originals.make_sound(name, folder / f"sound-{name}.wav")
        elif kind == "graphic" and text.strip():
            path = folder / f"title-{hashlib.sha256(text.encode()).hexdigest()[:12]}.png"
            _draw(path, lambda out: graphics.label(text, out, size=(1920, 1080)))
        elif kind == "graphic" and "arrow" in (words := {w.casefold() for x in wish["words"] for w in x.split()}):
            way = next((d for d in graphics.ARROWS if d in words), "right")
            path = folder / f"arrow-{way}.png"
            _draw(path, lambda out: graphics.arrow(out, direction=way))
        else:
            if kind == "graphic":
                rec["result"]["reason"] += "; a title bar can be drawn here if you give its words (--text)"
            return
        probe(path)
    except AssetSourceError as e:
        rec["problems"].append(f"making an original: {e}")
        return
    rec["result"] = {"status": "made here", "origin": "generated on this computer", "asset_id": f"gen-{path.stem}", "path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                     "bytes": path.stat().st_size, "source_url": None, "creator": None, "licence": None, "licence_url": None, "credit": "", "match": None, "facts": {},
                     "reason": "no file with clear rights was found; this one was made here and copies nothing"}
