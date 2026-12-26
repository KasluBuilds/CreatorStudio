"""`python -B -m topic_radar report --store DIR [--interest X ...] [--region HR] [--days 45] [--measure N] --out DIR`
`python -B -m topic_radar choose --report FILE --topic ID --angle TEXT --audience TEXT --question Q ... --by human:NAME --out FILE`

`report` writes report.json and report.md into a new or empty place in DIR; `choose` writes one file. Nothing is ever overwritten.
Exit codes: 0 written, 1 there is nothing to rank (the report is written and says why), 2 bad input or a refused choice."""
import argparse
import datetime as dt
import importlib
import json
import os
import sys
from pathlib import Path

from .report import choose, make_report, to_markdown


def read_store(folder: str, days: int) -> dict:
    """Items, observations, runs and source records from a folder of `topic_sources`."""
    if not Path(folder).is_dir():
        raise ValueError("the folder for --store does not exist")
    try:
        package = importlib.import_module("topic_sources")
    except ModuleNotFoundError as exc:
        if exc.name != "topic_sources":
            raise
        raise ValueError("the package topic_sources is not here, so its store cannot be read") from None
    store = package.Store(folder)
    items = store.items(since=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat(timespec="seconds"))
    return {"items": items, "observations": {i["id"]: store.observations(i["id"]) for i in items}, "runs": store.runs(),
            "sources": package.load_sources()}


def _new(files: dict[Path, str]) -> None:
    """Whole files or none under their names, and never over an existing one."""
    ready = {path: text.encode("utf-8", "replace") for path, text in files.items()}
    if taken := [p.name for p in ready if p.exists()]:
        raise ValueError(f"{', '.join(taken)} exists and is not replaced")
    parts = {path: path.with_name(f"{path.name}.{os.getpid()}.part") for path in ready}
    try:
        for path, data in ready.items():
            with open(parts[path], "xb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        for path, part in parts.items():
            os.link(part, path)                            # unlike a rename this fails everywhere when the name is taken
    finally:
        for part in parts.values():
            part.unlink(missing_ok=True)


def main(argv=None, look=None) -> int:
    p = argparse.ArgumentParser(prog="topic_radar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    a = commands.add_parser("report", help="rank what was collected")
    a.add_argument("--store", required=True)
    a.add_argument("--interest", action="append", default=[], help="an interest the creator has named (repeatable)")
    a.add_argument("--region", default="", help="for example HR")
    a.add_argument("--days", type=int, default=45, help="only items seen in the last so many days")
    a.add_argument("--measure", type=int, default=0, metavar="N", help="ask Wikimedia, GDELT and Hacker News about at most N of the first topics (network)")
    a.add_argument("--out", required=True, help="folder for report.json and report.md")
    b = commands.add_parser("choose", help="record what a person chose")
    b.add_argument("--report", required=True)
    b.add_argument("--topic", required=True)
    b.add_argument("--angle", required=True)
    b.add_argument("--audience", required=True)
    b.add_argument("--question", action="append", required=True)
    b.add_argument("--by", required=True, help="human:<name>")
    b.add_argument("--out", required=True)
    args = p.parse_args(argv)
    try:
        if args.command == "choose":
            choice = choose(json.loads(Path(args.report).read_text(encoding="utf-8")), args.topic, args.angle, args.audience, args.question, by=args.by)
            _new({Path(args.out): json.dumps(choice, ensure_ascii=False, indent=2) + "\n"})
            print(f"{choice['chosen_by']} chose: {choice['topic']['title']}")
            return 0
        out = Path(args.out)
        if any((out / n).exists() for n in ("report.json", "report.md")):
            raise ValueError("the folder for --out holds a report already; it is not replaced")
        if args.days < 1 or not 0 <= args.measure <= 10:
            raise ValueError("--days is at least 1 and --measure 0 to 10")
        if args.measure and look is None:
            import trends
            client = trends.open_client(max_requests=8 * args.measure, max_seconds=60.0 * args.measure)
            look = lambda topic: trends.look(topic, client=client)  # noqa: E731
        report = make_report(**read_store(args.store, args.days), interests=args.interest, region=args.region, measure=args.measure, look=look)
        texts = {out / "report.json": json.dumps(report, ensure_ascii=False, indent=2) + "\n", out / "report.md": to_markdown(report)}
        out.mkdir(parents=True, exist_ok=True)
        _new(texts)
        print(f"{len(report['topics'])} topic(s) in {out / 'report.md'}. Nothing was chosen.")
        return 0 if report["topics"] else 1
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
