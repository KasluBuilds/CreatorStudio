"""`python -B -m source_reading read --question Q ... (--url U ... | --report research_report.json) --folder DIR [--out new.json]`
`python -B -m source_reading report --reading new.json --folder DIR [--report research_report.json] --out NEW_FOLDER`"""
import argparse
import json
import sys
from pathlib import Path

from .reading import READ, read_sources, to_packet
from .report import build_report, save_report, to_markdown


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="source_reading", description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    w = commands.add_parser("report", help="join a saved reading into report.json and report.md; asks no site")
    w.add_argument("--reading", required=True, help="the file that `read --out` wrote")
    w.add_argument("--folder", required=True, help="the stored pages; every quote is compared with them again")
    w.add_argument("--report", help="the research_providers report the sources came from")
    w.add_argument("--out", required=True, help="a new folder")
    r = commands.add_parser("read", help="open sources and take quotes that match the questions")
    r.add_argument("--topic", default="")
    r.add_argument("--question", action="append", default=[])
    r.add_argument("--url", action="append", default=[])
    r.add_argument("--report", help="a research_providers report: its sources are opened in the given order")
    r.add_argument("--folder", required=True, help="where the text of the pages is kept")
    r.add_argument("--limit", type=int, default=12)
    r.add_argument("--out", help="write {reading, packet} to this new file")
    a = p.parse_args(argv)
    try:
        if a.out and Path(a.out).exists():
            raise ValueError(f"{a.out} already exists and is not replaced")
        d = json.loads(Path(a.report).read_text(encoding="utf-8")) if a.report else {}
        d = d.get("report", d)
        if a.command == "report":
            saved = json.loads(Path(a.reading).read_text(encoding="utf-8"))
            report = build_report(saved.get("reading", saved), a.folder, found=d or None)
            save_report(report, a.out)
            print(to_markdown(report))
            return 0 if any(q["quotes"] for q in report["questions"]) else 1
        sources = list(a.url)
        if a.report:
            sources += d["sources"]
            a.topic = a.topic or d.get("topic", "")
        got = read_sources(sources, a.question, a.folder, topic=a.topic, limit=a.limit)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for s in got.sources:
        print(f"{s.state:8} {s.statements:2} quote(s)  {s.title or s.url}" + (f"  [{s.reason}]" if s.reason else ""))
    for s in got.statements:
        print(f"\n  {s.id}  {s.url}\n    \"{s.quote}\"")
    for d in got.differences:
        print(f"\n  DIFFER ({d.what}): {d.first} and {d.second}. {d.note}")
    for q in got.unanswered:
        print(f"\n  no matching statement: {q}")
    if a.out:
        Path(a.out).write_text(json.dumps({"reading": got.to_dict(), "packet": to_packet(got)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if any(s.state == READ for s in got.sources) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
