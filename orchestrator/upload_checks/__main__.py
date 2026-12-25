"""python -B -m upload_checks incoming <folder> [--quick] | delivery <file> --for youtube ... | make-constant <file> --out <folder>

Exit codes: 0 usable, 1 something was refused or could not be checked, 2 wrong call."""
from __future__ import annotations

import argparse
import json
import os
import sys
from fractions import Fraction

from .conform import ConformError, make_constant
from .delivery import check_delivery
from .incoming import check_folder, play
from .model import REFUSED, UNKNOWN
from .platforms import PLATFORMS


def _lines(problems, indent: str = "  "):
    for p in problems:
        yield f"{indent}{p.level}: {p.code}: {p.message}"
        if p.what_to_do:
            yield f"{indent}  do: {p.what_to_do}"


def main(argv=None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="upload_checks", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("incoming")
    p.add_argument("folder")
    p.add_argument("--quick", action="store_true", help="read only the headers; damage inside a file is not found")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("delivery")
    p.add_argument("file")
    p.add_argument("--for", dest="places", nargs="+", required=True, choices=sorted(PLATFORMS))
    p.add_argument("--about", help='JSON file: {"title": ..., "text": ..., "tags": [...], "credits": [...]}')
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("make-constant")
    p.add_argument("file")
    p.add_argument("--out", required=True)
    p.add_argument("--rate", type=Fraction, help="for example 25 or 30000/1001; default: the usual rate nearest to the recording")
    p.add_argument("--sdr", action="store_true", help="turn an HDR picture into an ordinary one")
    a = ap.parse_args(argv)
    say = lambda *x: print(*x, file=out)
    try:
        if a.cmd == "make-constant":
            if a.rate is not None and not 1 <= a.rate <= 240:
                raise ValueError("--rate must be 1 to 240")
            c = make_constant(a.file, a.out, rate=a.rate, sdr=a.sdr)
            say(f"written: {c.file}\n  {float(c.frame_rate):.3f} pictures per second, {c.duration_s:.2f} s (original {c.original_duration_s:.2f} s). The original is unchanged.")
            if c.left_out:
                say(f"  not copied, because this ffmpeg cannot read it: {', '.join(c.left_out)}")
            return 0
        if a.cmd == "delivery":
            about = json.loads(open(a.about, encoding="utf-8-sig").read()) if a.about else None
            if about is not None and not isinstance(about, dict):
                raise ValueError("--about must hold a JSON object")
            played = play(a.file) if os.path.isfile(a.file) else None
            reports = [check_delivery(a.file, x, about, played=played) for x in a.places]
            if a.json:
                say(json.dumps([r.to_dict() for r in reports], indent=2, ensure_ascii=False))
            for r in reports if not a.json else ():
                say(f"{r.facts['platform']}: {r.verdict}")
                for line in _lines(r.problems):
                    say(line)
            return int(any(r.verdict in (REFUSED, UNKNOWN) for r in reports))
        rep = check_folder(a.folder, decode=not a.quick)
    except ConformError as exc:
        say(f"error: {exc}")
        return 1
    except (OSError, ValueError) as exc:
        say(f"error: {exc}")
        return 2
    if a.json:
        say(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False))
    else:
        say(f"{len(rep.files)} file(s): {rep.verdict}" + ("" if rep.decoded else " (headers only)"))
        for line in _lines(rep.problems):
            say(line)
        for f in rep.files:
            say(f"- {f.name}: {f.verdict}")
            for line in _lines(f.problems, "    "):
                say(line)
        for x in rep.left_out:
            say(f"- {x['name']}: would not be catalogued, {x['reason']}")
    return int(rep.verdict in (REFUSED, UNKNOWN))


if __name__ == "__main__":
    sys.exit(main())
