"""python -m reference_analysis <command>. See README.md."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from source_reading.web import Web

from . import measure as m, record as rec, sources as src

DEFAULT = Path(__file__).resolve().parents[2] / "Research" / "references"


def _show(r: dict) -> str:
    out = [f"{r['id']}  {r['title']}", f"  {r['creator'] or 'creator not stated'}, {r['platform']}, published {r['published'] or 'not stated'}, read {r['retrieved'][:10]}", f"  {r['url']}",
           f"  licence: {r['licence']['stated'] or 'not stated'}"]
    out += [f"  {p['metric']}: {p['value']:,} ({p['stated_by']}: {p['meaning']})" for p in r["popularity"]]
    out += [f"  {k}: {v}" for k, v in r["topic"].items()]
    out += [f"  measured {f['id']}: {json.dumps(f['value'])} {f['unit']}" for f in r["findings"]]
    out += [f"  seen {o['topic']} at {', '.join(f'{t:g}' for t in o['at_s'])} s: {o['note']} [{o['by']}]" for o in r["observations"]]
    out += [f"  asset {a['id']} ({a['kind']}, {a['at_s']:g} s): {a['what']}" for a in r["identified_assets"]]
    out += [f"  conclusion: {p['text']} [{', '.join(p['rests_on'])}]" for p in rec.principles_of(r)]
    out += [f"  limit: {x}" for x in r["limits"]] + [f"  unknown: {'; '.join(rec.unknown(r))}"]
    return "\n".join(out)


def _add(a, store: rec.Store) -> int:
    web = Web(max_requests=8)
    r, file = (src.youtube_video(web, a.url), None) if re.search(r"youtube\.com/|youtu\.be/", a.url) else src.peertube_video(web, a.url)
    r["topic"] = {k: v for k, v in (("topic", a.topic), ("why interesting (interpreted)", a.why), ("audience (interpreted)", a.audience)) if v}
    if file:
        folder = store.folder / "files"
        print(f"Loading {file['size'] / 1e6:.0f} MB ({r['licence']['id']}), only to measure it.", flush=True)
        got = src.download(web, r, file, folder)
        try:
            rec.add_measurements(r, m.measure(Path(got["path"])), got)
            if a.sheet:
                sheet = m.contact_sheet(Path(got["path"]), store.folder / "sheets" / f"{r['id']}.png", every_s=max(1.0, r["duration_s"] / 36))
                print(f"Overview: {sheet}")
        finally:
            if not a.keep:
                Path(got["path"]).unlink(missing_ok=True)
    print(_show(store.add(r)))
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="reference_analysis", description=__doc__)
    ap.add_argument("--store", type=Path, default=DEFAULT, help="folder of the records (default: Research/references)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("find", help="openly licensed videos about some words, most views first")
    p.add_argument("words")
    p.add_argument("--count", type=int, default=10)
    p = sub.add_parser("chart", help="music videos on a public chart; identity and numbers only")
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--trending", action="store_true")
    p.add_argument("--save", action="store_true")
    p = sub.add_parser("add", help="measure one PeerTube video, or register a YouTube video that you want to describe (observe)")
    p.add_argument("url")
    for name in ("topic", "why", "audience"):
        p.add_argument(f"--{name}", default="")
    p.add_argument("--keep", action="store_true", help="keep the video file")
    p.add_argument("--sheet", action="store_true", help="also save an overview of 36 pictures to look at")
    p = sub.add_parser("observe", help="add what a named viewer saw")
    p.add_argument("id")
    for name in ("section", "topic", "text", "by"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--at", type=float, nargs="+", required=True)
    p.add_argument("--principle", default="", help="the general rule it suggests")
    p = sub.add_parser("asset", help="add an asset that the video uses")
    p.add_argument("id")
    for name in ("kind", "what", "by"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--at", type=float, required=True)
    p.add_argument("--words", nargs="+", required=True)
    p.add_argument("--known-as")
    p.add_argument("--known-basis")
    p = sub.add_parser("show")
    p.add_argument("id", nargs="?")
    p = sub.add_parser("guide", help="principles for a planning step")
    p.add_argument("--tags", nargs="*", default=[])
    p.add_argument("--words", default="")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    store = rec.Store(a.store)
    try:
        if a.cmd == "find":
            for r in src.search_peertube(Web(max_requests=4), a.words, count=a.count):
                views = next((p["value"] for p in r["popularity"] if p["metric"] == "views"), None)
                print(f"{views} views  {(r['duration_s'] or 0) // 60} min  {r['licence']['id']}  {r['title']} | {r['creator']} | {r['url']}")
        elif a.cmd == "chart":
            web = Web(max_requests=4 + a.count)
            for r in src.chart(web, "https://kworb.net/youtube/trending.html" if a.trending else "https://kworb.net/youtube/", count=a.count):
                src.youtube_identity(web, r)
                if a.save:
                    store.add(r)
                print(f"{r['id']}  {r['popularity'][0]['value']}. {r['title']} | {r['creator']} | {r['popularity'][1]['value']:,} {r['popularity'][1]['meaning']}")
        elif a.cmd == "add":
            return _add(a, store)
        elif a.cmd in ("observe", "asset"):
            r = store.load(a.id)
            if a.cmd == "observe":
                rec.observe(r, section=a.section, topic=a.topic, at_s=a.at, text=a.text, by=a.by, principle=a.principle)
            else:
                rec.identify_asset(r, kind=a.kind, what=a.what, at_s=a.at, words=a.words, known_as=a.known_as, known_basis=a.known_basis, by=a.by)
            store.save(r)
            print("saved")
        elif a.cmd == "show":
            if a.id:
                print(_show(store.load(a.id)))
            else:
                good, bad = store.all()
                print("\n".join([f"{r['id']}  {'measured' if r['measured'] else 'not measured'}  {r['title']}" for r in good] + [f"UNUSABLE {b}" for b in bad]) or "no references yet")
        else:
            g = rec.guide(store.all()[0], tags=a.tags, words=a.words)
            if a.json:
                print(json.dumps(g, ensure_ascii=False, indent=1))
            else:
                for x in g["principles"]:
                    print(f"- [{', '.join(x['tags'])}] {x['examples'][0]['text']}  ({len(set(x['references']))} reference(s); {x['examples'][0]['because']})")
                print("measured:", json.dumps(g["measured_ranges"]))
                print(g["caution"])
    except (src.SourceError, rec.RecordError, m.MeasureError) as e:
        print(f"NOT DONE: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
