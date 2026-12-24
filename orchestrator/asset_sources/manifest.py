"""The asset manifest: plain JSON data that says which file satisfies which need and why it may be used.

One entry per satisfied need, and one need per asset (the editor accepts an asset id once). Only usable media is in
here; quarantined and unmet needs are in the outcomes.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from edit_plan.schema import ORIGINS, RIGHTS

from .problems import AssetSourceError

MANIFEST_VERSION = "asset-manifest/0.1"
SOURCE_KEYS = ("source_id", "path", "frame_rate", "duration_frames", "content_hash", "origin", "has_video", "has_audio",
               "is_still", "asset_id", "rights", "need_id", "kind", "keywords")
_TYPES = {"source_id": str, "path": str, "frame_rate": dict, "duration_frames": int, "content_hash": str, "origin": str,
          "has_video": bool, "has_audio": bool, "is_still": bool, "asset_id": str, "rights": str, "need_id": str,
          "kind": str, "keywords": list}


def build_manifest(entries: list[dict], size: tuple[int, int], rate: tuple[int, int]) -> dict:
    credits = [e["attribution"] for e in entries if e["attribution"]]
    text = "\n".join(["Media credits:", *(f"- {c}" for c in dict.fromkeys(credits))]) if credits else ""
    return {"schema_version": MANIFEST_VERSION, "width": size[0], "height": size[1],
            "frame_rate": {"num": rate[0], "den": rate[1]}, "assets": entries, "attribution_text": text}


def manifest_to_sources(manifest: Mapping[str, Any]) -> list[dict]:
    """The satisfied assets as plain dicts: every `edit_plan.SourceEntry` field (the hash is called `content_hash`
    there), plus `need_id`, `kind` and `keywords`, which the editor uses to place them. The manifest may have been
    edited or damaged on disk, so it is checked again and refused as a whole when an entry is not sound."""
    if not isinstance(manifest, Mapping) or manifest.get("schema_version") != MANIFEST_VERSION \
            or not isinstance(manifest.get("assets"), list):
        raise AssetSourceError("MANIFEST_INVALID", f"not a manifest of version {MANIFEST_VERSION}")
    out, seen = [], set()
    for i, a in enumerate(manifest["assets"]):
        bad = [k for k, t in _TYPES.items() if not isinstance(a, Mapping) or type(a.get(k)) is not t]
        if not bad:
            rate = a["frame_rate"]
            checks = {"asset_id": a["asset_id"] and a["asset_id"] not in seen,
                      "path": a["path"], "need_id": a["need_id"],
                      "content_hash": re.fullmatch(r"[0-9a-f]{64}", a["content_hash"]),
                      "origin": a["origin"] in ORIGINS and a["origin"] not in ("generated_speech", "creator_recording"),
                      "rights": a["rights"] in RIGHTS, "duration_frames": a["duration_frames"] > 0,
                      "keywords": all(isinstance(k, str) for k in a["keywords"]),
                      "frame_rate": set(rate) == {"num", "den"} and all(type(v) is int and v > 0 for v in rate.values())}
            bad = [k for k, ok in checks.items() if not ok]
        if bad:
            raise AssetSourceError("MANIFEST_INVALID", f"assets[{i}]: {', '.join(bad)}")
        seen.add(a["asset_id"])
        out.append({k: a[k] for k in SOURCE_KEYS})
    return out
