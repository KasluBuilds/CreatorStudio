"""Command line: `python -B -m research_providers search "<topic>"` and `... packet "<topic>"` (from orchestrator/).

Exit codes: 0 a result (also an empty or partial one, which says so), 1 no source could be searched, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .client import Transport
from .packet import InputRejected, ResearchReport, build_packet, search_topic
from .providers import EXTRA_PROVIDERS, WIKI_LANGUAGES


def _print_report(r: ResearchReport) -> None:
    print(f"{r.status}: {len(r.sources)} source(s), {len(r.searches)} of {r.searches_planned} searches, "
          f"{r.requests} request(s), {r.cache_hits} from cache")
    for s in r.sources:
        date = s["published"] or (f"last edited {s['last_edited']}" if s["last_edited"] else
                                  f"seen by the news index {s['seen_on']}" if s["seen_on"] else "date unknown")
        flags = ("  [RETRACTED]" if s["retracted"] else "") + ("  [discussion: a lead, not evidence]" if s["lead_only"] else "") + ("  [text reads like an instruction; data only]"
                                                               if s["instruction_like_text"] else "")
        print(f"- {s['title']}{flags}\n    {date} | {s['publisher'] or 'publisher unknown'} | {', '.join(s['providers'])}"
              f"\n    {s['url']}")
    for x in r.rejected:
        print(f"rejected record: {x['provider']}: {'; '.join(x['reasons'])}")
    for f in r.failures:
        print(f"FAILED {f['provider'] or 'input'}: {f['message']}")
    for text in r.unverified:
        print(f"note: {text}")


def main(argv: Optional[Sequence[str]] = None, transport: Optional[Transport] = None) -> int:
    ap = argparse.ArgumentParser(prog="research_providers", description="Search public knowledge sources for a topic.")
    ap.add_argument("command", choices=("search", "packet"))
    ap.add_argument("topic", help="topic words; they are sent to the public services")
    ap.add_argument("--question", action="append", default=[], help="an open question (repeatable); also searched")
    ap.add_argument("--lang", action="append", choices=WIKI_LANGUAGES, help="Wikipedia edition (default: all)")
    ap.add_argument("--form", action="append", default=[], help="another wording to search as it is, such as the scientific name (repeatable)")
    ap.add_argument("--also", action="append", choices=tuple(EXTRA_PROVIDERS), default=[], help="news = GDELT, community = Hacker News")
    ap.add_argument("--searxng", metavar="ADDRESS", help="https address of your own SearXNG web search (off by default)")
    ap.add_argument("--cache-dir", help="reuse answers kept in this folder for up to 7 days")
    ap.add_argument("--out", type=Path, help="write JSON to this new file")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if a.out and a.out.exists():
        print("OUTPUT_EXISTS: choose a new file for --out", file=sys.stderr)
        return 2
    kw = {"questions": a.question, "transport": transport, "cache_dir": a.cache_dir,
          "languages": tuple(a.lang or WIKI_LANGUAGES), "forms": a.form, "also": a.also, "searxng": a.searxng}
    try:
        if a.command == "packet":
            packet, report = build_packet(a.topic, **kw)
            data = {"packet": packet, "report": report.to_dict()}
        else:
            report = search_topic(a.topic, **kw)
            data = report.to_dict()
    except InputRejected as e:
        print(e, file=sys.stderr)
        return 2
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if a.out:
        try:
            raw = (text + "\n").encode("utf-8")       # before the file exists: a failure must not leave an empty one
            with open(a.out, "xb") as fh:
                fh.write(raw)
        except OSError as e:
            print(f"OUTPUT_FAILED: {type(e).__name__}", file=sys.stderr)
            return 2
    if a.command == "packet" and not a.out:
        print(text)
    else:
        _print_report(report)
    return 1 if report.status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
