"""`python -B -m trends look "<topic>" [--article hr=NAME] [--words "english words"] [--interest I ...] [--cache-dir DIR] [--out new.json]`
`python -B -m trends top [--edition hr] [--interest I ...] [--cache-dir DIR] [--out new.json]`

Exit codes: 0 at least one signal has numbers, 1 none has, 2 bad input."""
import argparse
import json
import sys
from pathlib import Path

from .brief import build_brief, fit, to_markdown
from .sources import EDITIONS, FetchError, daily_top, look, open_client


def main(argv=None, transport=None) -> int:
    p = argparse.ArgumentParser(prog="trends", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    a = commands.add_parser("look", help="how much attention a topic gets, and whether that changed")
    a.add_argument("topic")
    a.add_argument("--article", action="append", default=[], metavar="EDITION=NAME", help="the Wikipedia article when its name differs from the topic")
    a.add_argument("--words", default="", help="English words for news and Hacker News")
    b = commands.add_parser("top", help="the most viewed Wikipedia articles of the newest day")
    b.add_argument("--edition", choices=EDITIONS, default="hr")
    b.add_argument("--limit", type=int, default=30)
    for c in (a, b):
        c.add_argument("--interest", action="append", default=[], help="an interest the creator has named (repeatable)")
        c.add_argument("--cache-dir", help="reuse the answers of today kept in this folder")
        c.add_argument("--out", help="write JSON to this new file")
    args = p.parse_args(argv)
    client = open_client(transport, cache_dir=args.cache_dir)
    try:
        if args.out and Path(args.out).exists():
            raise ValueError("the file for --out exists and is not replaced")
        if args.command == "look":
            if not all("=" in x for x in args.article):
                raise ValueError("--article is written EDITION=NAME, for example hr=Bukovača")
            data = build_brief(args.topic, look(args.topic, articles=dict(x.split("=", 1) for x in args.article), words=args.words, client=client), interests=args.interest)
            text, good = to_markdown(data), any(p["out_of"] != 0 for s in data["measured"] for p in s["series"])
        else:
            data = daily_top(args.edition, client=client, limit=args.limit)
            good = bool(data["articles"])
            for x in data["articles"]:
                x["shares_words_with"] = [f["interest"] for f in fit([x["title"]], args.interest)]
            text = "\n".join([f"{data['counted']}, {data['day']}, counted by {data['counted_by']}", *(
                f"{x['views']:>9}  {x['title']}" + (f"   [shares a word with: {', '.join(x['shares_words_with'])}]" if x["shares_words_with"] else "") for x in data["articles"])])
        print(text)
        if args.out:
            Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    except (ValueError, OSError, FetchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, FetchError) else 2
    return 0 if good else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
