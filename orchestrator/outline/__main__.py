"""`python -B -m outline build --topic T --question Q ... [--reading result.json] [--checked ID=human:Name] [--promise P] --out new_folder`
`python -B -m outline check outline.json` | `python -B -m outline compare outline.json transcript.json`"""
import argparse
import json
import sys
from pathlib import Path

from .build import build_outline, compare_with_transcript, to_markdown
from .model import Outline, OutlineError, check


SAID = {"covered": "words found", "partly": "some words", "missing": "no words found", "look_yourself": "look yourself"}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="outline", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--topic", required=True)
    b.add_argument("--question", action="append", default=[])
    b.add_argument("--reading", help="the file `source_reading read --out` wrote; without --question its questions are used")
    b.add_argument("--checked", action="append", default=[], metavar="ID=human:NAME", help="a quote this person has judged to be right")
    b.add_argument("--promise", default="")
    b.add_argument("--language", default="hr")
    b.add_argument("--out", required=True, help="folder for outline.json and outline.md; existing files are not replaced")
    c = sub.add_parser("check")
    c.add_argument("outline")
    d = sub.add_parser("compare", help="after filming: which sections the transcript seems to cover")
    d.add_argument("outline")
    d.add_argument("transcript", help="JSON with rows of text and start_s (a media_analysis transcript or a list)")
    a = p.parse_args(argv)
    try:
        if a.command == "build":
            reading = _read(a.reading) if a.reading else None
            reading = reading.get("reading", reading) if reading else None
            folder = Path(a.out)
            taken = [n for n in ("outline.json", "outline.md") if (folder / n).exists()]
            if taken:
                raise OutlineError([f"{taken[0]} already exists in the folder and is not replaced"])
            o, findings = build_outline(a.topic, a.question or (reading or {}).get("questions", ()), reading=reading, promise=a.promise, language=a.language,
                                        checked=dict(x.partition("=")[::2] for x in a.checked))
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "outline.json").write_text(json.dumps(o.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (folder / "outline.md").write_text(to_markdown(o, findings), encoding="utf-8")
            print(f"{len(o.sections)} sections, {len(o.facts)} facts, {len(o.open_questions)} open question(s)")
        else:
            o = Outline.from_dict(_read(a.outline))
            findings = check(o)
            if a.command == "compare":
                t = _read(a.transcript)
                for r in compare_with_transcript(o, t["segments"] if isinstance(t, dict) else t):
                    at = f" (from {r['first_place_s']:.0f} s)" if r["first_place_s"] is not None else ""
                    print(f"{SAID[r['state']]:14} {r['question']}{at}" + (f"; not heard: {', '.join(r['facts_not_heard'])}" if r["facts_not_heard"] else ""))
                return 1 if any(f.level == "error" for f in findings) else 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for f in findings:
        print(f"  {f.level} {f.code} {f.where}: {f.message}")
    return 1 if any(f.level == "error" for f in findings) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
