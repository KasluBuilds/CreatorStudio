"""python -m asset_hunt <command>. See README.md."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from assets.models import AssetError

from . import catalogue
from .hunt import HuntError, hunt
from .providers import Transport

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="asset_hunt", description=__doc__)
    ap.add_argument("--assets", type=Path, default=ROOT / "Assets", help="asset folder (default: Assets)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("hunt", help="look for one identified asset of a reference record")
    p.add_argument("reference")
    p.add_argument("asset")
    p.add_argument("--references", type=Path, default=ROOT / "Research" / "references")
    p.add_argument("--text", default="", help="words for a title bar, if one has to be drawn")
    p = sub.add_parser("find", help="files that fit some words")
    p.add_argument("words", nargs="?", default="")
    p.add_argument("--kind", default="")
    p.add_argument("--usable", action="store_true", help="only files that may be used now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("words", help="add words, e.g. Croatian ones, under which the Editor finds the file")
    p.add_argument("asset_id")
    p.add_argument("words", nargs="+")
    p = sub.add_parser("reject", help="a file shows a mark, is not what was wanted, or its licence is doubtful")
    p.add_argument("asset_id")
    p.add_argument("--by", required=True, help="who looked")
    p.add_argument("--why", required=True)
    p.add_argument("--watermark", action="store_true")
    p = sub.add_parser("approve", help="for a person: confirm the licence of one file after looking at its source page")
    p.add_argument("asset_id")
    p.add_argument("--by", required=True, help="your name")
    p.add_argument("--note", required=True, help="what you checked")
    p.add_argument("--no-watermark", action="store_true", help="you looked at or listened to the file and it carries no mark")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "hunt":
            from reference_analysis.record import Store
            r = hunt(Store(a.references).load(a.reference), a.asset, a.assets, Transport(), text=a.text)
            print(f"{r['id']}: {r['asset']['kind']}, {r['asset']['what']}")
            if r["exact_work"]:
                print(f"  exact work: {r['exact_work']}")
            for x in r["looked_at"]:
                print(f"  {x['decision']}: {x['title']} | {x['creator'] or 'no maker'} | {x['licence'] or 'no usable licence'} | match {x['match']}{' | ' + x['why'] if x['why'] else ''}")
            for x in r["problems"]:
                print(f"  problem: {x}")
            print(f"  result: {json.dumps(r['result'], ensure_ascii=False)}")
        elif a.cmd == "find":
            got = catalogue.find(a.assets, a.words, a.kind, a.usable)
            if a.json:
                print(json.dumps(got, ensure_ascii=False, indent=1))
            else:
                for x in got:
                    print(f"{x['asset_id']}  [{x['kind']}] {x['title']} | {x['state']} | {x['path']}" + (f" | credit: {x['credit']}" if x["credit"] else ""))
                print(f"{len(got)} found, {sum(x['usable'] for x in got)} may be used now")
            for name in catalogue.hunts(a.assets)[1]:
                print(f"UNUSABLE RECORD {name}", file=sys.stderr)
        elif a.cmd == "words":
            print(a.asset_id, ", ".join(catalogue.add_words(a.assets, a.asset_id, a.words)))
        elif a.cmd == "reject":
            print(a.asset_id, catalogue.reject(a.assets, a.asset_id, a.by, a.why, watermark=a.watermark))
        else:
            print(a.asset_id, catalogue.approve(a.assets, a.asset_id, a.by, a.note, watermark_checked=a.no_watermark))
    except (HuntError, AssetError, ValueError) as e:                      # RecordError of the reference is a ValueError
        print(f"NOT DONE: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
