"""What the Editor asks: which file fits these words, where is it, may it be used, and what has to be credited."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from asset_sources.resolver import name_problem
from assets.library import AssetLibrary
from assets.models import AssetError, AssetRecord, State
from assets.rights import UseContext

from .hunt import SCHEMA, HuntError, _words


def hunts(root: Path) -> tuple[list[dict], list[str]]:
    good, bad = [], []
    for p in sorted((Path(root) / "hunts").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d["schema"] != SCHEMA or not isinstance(d["result"]["status"], str) or not d["reference"]["url"]:
                raise ValueError
            good.append(d)
        except (OSError, ValueError, KeyError, TypeError):
            bad.append(p.name)
    return good, bad


def find(root: Path, words: str = "", kind: str = "", usable_only: bool = False) -> list[dict]:
    """Best match first. `usable` is decided now, from the library and the file itself, never from the hunt record."""
    root = Path(root)
    library, asked, out = AssetLibrary(root / "library"), _words(words), []
    known = {a.asset_id: a for a in library.all()}
    for h, r in ((h, r) for h in hunts(root)[0] for r in [h["result"], *h.get("earlier", [])]):
        a = h["asset"]
        if not r.get("asset_id") or (kind and a["kind"] != kind):
            continue
        rec = known.get(r["asset_id"])
        title = rec.title if rec else r["origin"]
        have = _words(" ".join([title, a["what"], *a["words"], *(rec.tags if rec else [])]))
        match = len(asked & have) / len(asked) if asked else 1.0
        if match == 0:
            continue
        if rec:
            usable = library.cleared_for(rec.asset_id, UseContext())
            path = library.root / rec.file_path if rec.managed_copy else Path(rec.file_path)
            state = "approved" if usable else {State.QUARANTINED: "waiting for a person"}.get(rec.state, rec.state.value)
            credit = rec.attribution_text
        else:
            path = (root / r["path"]).resolve()
            usable = r["status"] == "made here" and (root / "generated").resolve() in path.parents and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == r["sha256"]
            state, credit = ("made here" if usable else "missing or changed"), ""
        if usable or not usable_only:
            out.append({"asset_id": r["asset_id"], "kind": a["kind"], "title": title, "state": state, "usable": usable, "path": str(path), "credit": credit, "licence": r["licence"],
                        "source_url": r["source_url"], "found_for": {"reference": h["reference"]["id"], "reference_url": h["reference"]["url"], "at_s": a["at_s"], "what": a["what"]},
                        "facts": r["facts"], "match": round(match, 2)})
    return sorted(out, key=lambda x: (-x["match"], not x["usable"], x["asset_id"]))


def reject(root: Path, asset_id: str, by: str, why: str, *, watermark: bool = False) -> str:
    """A viewer found something wrong with the file. It stays on disk with its record, is never offered again by a hunt and can
    not be used. Anyone may reject; only a person may approve."""
    if not by.strip() or not why.strip():
        raise HuntError("say who looked and what is wrong")
    library = AssetLibrary(Path(root) / "library")
    if asset_id not in {a.asset_id for a in library.all()}:
        raise HuntError("no such asset in the library")
    if watermark:
        library.update_rights(asset_id, watermark_status="watermarked")
    return library.reject(asset_id, f"{why.strip()[:300]} [{by.strip()[:80]}]").state.value


def add_words(root: Path, asset_id: str, words: list[str]) -> list[str]:
    """Words under which the Editor should find the file. Its search words come from the speech, so a file with an English title is
    only found in a Croatian video after Croatian words were added. The rights facts and an approval stay as they are."""
    new = [w for x in words if (w := " ".join(x.split())[:60])]
    library = AssetLibrary(Path(root) / "library")
    if not new or asset_id not in {a.asset_id for a in library.all()}:
        raise HuntError("no words given" if not new else "no such asset in the library")
    rec = library._must(asset_id)
    tags = list(dict.fromkeys([*rec.tags, *new]))
    try:                                                 # the library refuses to load a record that breaks its rules, so ask before saving
        AssetRecord.from_dict({**rec.to_dict(), "tags": tags})
    except (AssetError, ValueError, TypeError) as e:
        raise HuntError(f"these words cannot be added: {e}") from None
    rec.tags = tags
    library._log(rec, "words_added", words=new)
    library._save()
    return rec.tags


def approve(root: Path, asset_id: str, person: str, note: str, *, watermark_checked: bool) -> str:
    """A named person confirms that the source page gives this licence and that the file has no watermark. Programs never call this."""
    if problem := name_problem(person):
        raise HuntError(problem)
    if not note.strip():
        raise HuntError("say what you checked")
    if not watermark_checked:
        raise HuntError("look at or listen to the file first: it must not carry a watermark or a spoken mark")
    library = AssetLibrary(Path(root) / "library")
    if asset_id not in {a.asset_id for a in library.all()}:
        raise HuntError("no such asset in the library")
    if library.get(asset_id).state is State.REJECTED:
        raise HuntError("this file was rejected; it stays rejected")
    library.update_rights(asset_id, watermark_status="clear")
    return library.attest(asset_id, person, "human_review", note).state.value
