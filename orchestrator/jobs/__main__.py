"""python -B -m jobs <command>

  list                                        every job with its status
  show SLUG [--json]                          one job in full
  snapshot --out FILE [--watch SECONDS]       write everything to one JSON file for the dashboard; --watch repeats until Ctrl+C

--prices FILE (price list of the package costs) adds estimates. Exit codes: 0 fine, 2 error. Nothing in a project is ever changed."""
import argparse
import json
import sys
from pathlib import Path

from .snapshot import build_snapshot, project_folders, watch, write_snapshot
from .job import read_job

STUDIO = Path(__file__).resolve().parents[2]
WORDS = {"waiting": "waiting for a person", "not_started": "not started"}


def _took(s) -> str:
    return "" if s is None else f", {s:.0f} s" if s < 90 else f", {s / 60:.0f} min"


def _money(sums) -> str:
    return " + ".join(f"{v:g} {c}" for c, v in (sums or {}).items())


def _size(n) -> str:
    return "size unknown" if n is None else f"{n} bytes" if n < 10_000 else f"{n / 1e6:.2f} MB" if n < 1e9 else f"{n / 1e9:.2f} GB"


def _line(j: dict) -> str:
    p = j.get("progress")
    return f"{WORDS.get(j['status'], j['status']):<21} {j['slug']}" + (f"  {p['done']} of {p['total']} stages" if p else "") + f"  {j['reason']}"


def _show(j: dict) -> list[str]:
    out = [f"{j['title']} ({j['slug']})", _line(j)]
    if j["status"] != "damaged":
        out += ["", "Stages (a stage can take seconds or hours; the count says nothing about time)"]
        out += [f"  {s['status']:<12} {s['id']}{_took(s['duration_s'])}" + (f", attempt {s['attempts']}" if s["attempts"] > 1 else "") for s in j["stages"]]
        if j["operation"]:
            out += ["", f"{'Now' if j['status'] == 'running' else 'Not finished'}: {j['operation']['what']} (since {j['operation']['since']})"]
        for title, rows in (("Questions", [f"{q['code']} at {q['stage']}: {q['message']}" for q in j["questions"]]), ("To be checked by a person", [f"{a['stage']}: {a['what']}" for a in j["approvals"]]),
                            ("Failed", [f"{f['stage']}: {f['message']}" for f in j["failed"]]),
                            ("Files", [f"{o['path']}: " + ("missing" if not o["exists"] else _size(o["size"]) + (", size has changed" if o["changed"] else "")) for o in j["outputs"]]),
                            ("Quality control", [f"{q['what']}: {q['verdict']}" + ("" if q["current"] else " (from an earlier attempt)") for q in j["quality"]]),
                            ("Warnings", j["warnings"])):
            if rows:
                out += ["", title] + [f"  {r}" for r in rows]
        if c := j["costs"]:
            s = c["summary"]
            out += ["", f"Costs: {c['entries']} entries" + (f", {c['damaged_lines']} damaged lines" if c["damaged_lines"] else "")]
            if s:
                out += [f"  estimate: {'at least ' if s['unknown'] and s['estimated'] else ''}{_money(s['estimated']) or 'unknown'}", f"  charged by providers: {_money(s['charged']) or 'nothing reported'}"]
            out += [f"  {c['reason']}"] if c["reason"] else []
    if j["next"]:
        out += ["", "Next (commands run in the folder orchestrator)"] + [f"  {n}" for n in j["next"]]
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="jobs", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=str(STUDIO), help=argparse.SUPPRESS)
    p.add_argument("--prices")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    c = sub.add_parser("show")
    c.add_argument("slug")
    c.add_argument("--json", action="store_true")
    c = sub.add_parser("snapshot")
    c.add_argument("--out", required=True)
    c.add_argument("--watch", type=float, metavar="SECONDS")
    a = p.parse_args(argv)
    root = Path(a.root)
    try:
        prices = None
        if a.prices:
            from costs import load_prices
            prices = load_prices(a.prices)
        if a.command == "list":
            s = build_snapshot(root, prices=prices)
            print("\n".join([_line(j) for j in s["jobs"]] + [f"note: {n}" for n in s["notes"]]) or "there are no jobs")
        elif a.command == "show":
            folder = next((f for f in project_folders(root)[0] if f.name == a.slug), None)
            if folder is None:
                raise ValueError(f"there is no job {a.slug!r}; see: python -B -m jobs list")
            j = read_job(folder, prices=prices)
            print(json.dumps(j, indent=2, ensure_ascii=False) if a.json else "\n".join(_show(j)))
        elif a.watch is None:
            s = build_snapshot(root, prices=prices)
            write_snapshot(Path(a.out), s, root)
            print(f"{len(s['jobs'])} job(s) written")
        elif not 1 <= a.watch <= 3600:
            raise ValueError("--watch takes 1 to 3600 seconds")
        else:
            write_snapshot(Path(a.out), build_snapshot(root, prices=prices, every=a.watch), root)      # a bad path is an error at once
            print(f"writing every {a.watch:g} s, stop with Ctrl+C", flush=True)
            watch(Path(a.out), root, a.watch, prices)
        return 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, ImportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")       # a console that cannot show a letter must not stop the command
    sys.exit(main())
