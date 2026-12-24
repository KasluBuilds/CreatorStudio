"""Command line. Exit codes: 0 done, 1 done but not every need is satisfied, 2 refused (a coded message on stderr)."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from assets import AssetRequest, MediaType, ProviderError, UseContext
from assets.acquisition import classify

from . import graphics
from .commons import WikimediaCommonsProvider
from .problems import AssetSourceError
from .resolver import SATISFIED, resolve_needs, write_json
from .transport import HttpsTransport


def _size(text: str) -> tuple[int, int]:
    w, _, h = text.partition("x")
    return int(w), int(h)


def _search(a) -> int:
    provider = WikimediaCommonsProvider(HttpsTransport())
    found = provider.search(AssetRequest(keywords=[a.terms], media_types=[MediaType(a.media)]), a.limit)
    rows = []
    for c in found:
        cl = classify(c, UseContext(), dt.date.today().isoformat())
        rows.append({"title": c.title, "source_url": c.source_url, "status": cl.outcome, "reasons": cl.reasons,
                     **provider.details[c.external_id]})
    print(json.dumps({"results": rows, "problems": provider.last_problems}, indent=2, ensure_ascii=False))
    return 0


def _card(a) -> int:
    g = graphics.title_card(a.title, a.out, subtitle=a.subtitle, size=a.size)
    graphics.write_provenance(g)
    print(json.dumps(g.to_dict(), indent=2, ensure_ascii=False))
    return 0


def _needs(a) -> int:
    try:
        needs = json.loads(Path(a.needs).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise AssetSourceError("NEEDS_UNREADABLE", f"{Path(a.needs).name}: {type(e).__name__}") from None
    providers = [WikimediaCommonsProvider(HttpsTransport())] if a.search_external or a.allow_external else []
    res = resolve_needs(needs, workdir=a.workdir, library=a.library, providers=providers, attestations=a.attestations,
                        allow_external=a.allow_external, size=a.size, frame_rate=a.fps, private_terms=a.private_term)
    write_json(Path(a.workdir) / "asset_manifest.json", res.manifest)
    write_json(Path(a.workdir) / "need_outcomes.json", {k: v for k, v in res.to_dict().items() if k != "manifest"})
    for o in res.outcomes:
        print(f"{o.status:12} {o.kind:11} {o.need_id}  " + "; ".join(f"{r['code']} {r['message']}".strip() for r in o.reasons))
    for p in res.problems:
        print(f"problem      {p['code']} {p['message']}")
    return 0 if all(o.status == SATISFIED for o in res.outcomes) else 1


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="asset_sources", description=__doc__)
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("search", help="search Wikimedia Commons (network; downloads nothing)")
    s.add_argument("terms")
    s.add_argument("--media", choices=[m.value for m in MediaType], default="image")
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(run=_search)
    s = sub.add_parser("card", help="draw a title card (offline)")
    s.add_argument("title")
    s.add_argument("--out", required=True)
    s.add_argument("--subtitle", default="")
    s.add_argument("--size", type=_size, default=(1920, 1080), help="1920x1080 or 1080x1920")
    s.set_defaults(run=_card)
    s = sub.add_parser("needs", help="resolve a needs.json into a manifest (offline unless an external option is given)")
    s.add_argument("needs")
    s.add_argument("--workdir", required=True)
    s.add_argument("--library", help="asset library folder, or a folder of files with .rights.json sidecars")
    s.add_argument("--attestations", help="JSON list of templates filled in by a person")
    s.add_argument("--search-external", action="store_true", help="also search Wikimedia Commons, download nothing")
    s.add_argument("--allow-external", action="store_true", help="also download candidates into quarantine")
    s.add_argument("--private-term", action="append", default=[], help="a word that must never be sent out; repeatable")
    s.add_argument("--size", type=_size, default=(1920, 1080))
    s.add_argument("--fps", default="25", help="timeline frame rate, e.g. 25 or 30000/1001")
    s.set_defaults(run=_needs)
    a = p.parse_args(argv)
    try:
        return a.run(a)
    except (AssetSourceError, ProviderError) as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
