"""`python -B -m research_package build --choice choice.json --out NEW_FOLDER [--form TEXT] [--also news] [--language hr|en]`
`python -B -m research_package check FOLDER`
`python -B -m research_package paraphrase FOLDER --claim ID --text TEXT --by human:NAME`
Exit codes: 0 usable, 1 no quote was found, or the check found problems, 2 bad input or nothing was made."""
import argparse
import json
import sys
from pathlib import Path

from outline.model import reads_like_a_line

from .build import add_paraphrase, build
from .check import check
from .choice import load_choice


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="research_package", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="searches and reads public sources; the same command continues a run that stopped")
    b.add_argument("--choice", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--form", action="append", default=[], help="another wording to search, such as the scientific name")
    b.add_argument("--also", action="append", default=[], help="news or community")
    b.add_argument("--language", default="", help="of the suggestions: hr or en; default: that of the questions")
    c = sub.add_parser("check", help="compares a package with its stored pages; asks no site")
    c.add_argument("folder")
    w = sub.add_parser("paraphrase", help="keeps a person's own wording of a quote")
    w.add_argument("folder")
    for name in ("--claim", "--text", "--by"):
        w.add_argument(name, required=True)
    a = p.parse_args(argv)
    try:
        if a.command == "build":
            made = build(load_choice(a.choice), a.out, also=a.also, forms=a.form, language=a.language)
            print(f"{len(made['claims'])} quote(s) from {len({x['source'] for x in made['claims']})} source(s), "
                  f"{len(made['conflicts'])} conflict(s), "
                  f"{sum(x.get('code') in ('UNANSWERED', 'NOT_STATED', 'PERHAPS_NO_ANSWER') for x in made['unknowns'])} open question(s): "
                  f"{Path(a.out) / 'package.md'}")
            return 0 if made["claims"] else 1
        if a.command == "paraphrase":
            if reads_like_a_line(add_paraphrase(a.folder, a.claim, a.text, a.by)["text"]):
                print("note: it reads like a line to speak; it was kept as you wrote it")
            return 0
        found = check(json.loads((Path(a.folder) / "package.json").read_text(encoding="utf-8")), a.folder)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (KeyError, TypeError, AttributeError) as exc:
        print(f"error: a file has not the expected form ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 2
    for x in found:
        print(f"{x.code} {x.where}: {x.message}")
    print("consistent with the stored pages; whether it is true was not checked" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
