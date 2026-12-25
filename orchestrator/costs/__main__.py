"""python -B -m costs <command>

  show PROJECT [PROJECT ...] [--prices FILE] [--json]      what the jobs used and cost
  record PROJECT --kind api_call|local_compute|service_call|storage [--stage S] [--provider P] [--model M] ...
  import-stages PROJECT                                    stage times from the project's event log
  import-claude PROJECT FILE --provider P [--stage S]      token counts from a Claude Code transcript or stream-json file
  check PROJECT [PROJECT ...] [--prices FILE]              damaged lines, retries of nothing, old prices

PROJECT is a project folder. Exit codes: 0 fine, 1 check found something, 2 error."""
import argparse
import json
import sys
from pathlib import Path

from creator_state.util import LockTimeout

from .adapters import claude_entries, stage_entries
from .ledger import KINDS, TOKENS, CostError, Ledger, ledger_file
from .prices import load_prices
from .summary import render, summarize


def _folder(text: str) -> Path:
    p = Path(text).resolve()
    if not p.is_dir():
        raise CostError(f"no such folder: {text}")
    return p


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="costs", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    for n in ("show", "check"):
        c = sub.add_parser(n)
        c.add_argument("projects", nargs="+", metavar="PROJECT")
        c.add_argument("--prices")
    sub.choices["show"].add_argument("--json", action="store_true")
    c = sub.add_parser("record")
    c.add_argument("project")
    c.add_argument("--kind", required=True, choices=KINDS)
    for n in ("job", "stage", "provider", "model", "retry-of", "fallback-from", "currency", "outcome", "note", "time"):
        c.add_argument(f"--{n}")
    for n in (*TOKENS, "calls", "attempt"):
        c.add_argument("--" + n.replace("_", "-"), type=int)
    c.add_argument("--duration-s", type=float)
    c.add_argument("--charged", type=float, help="only an amount the provider reported")
    sub.add_parser("import-stages").add_argument("project")
    c = sub.add_parser("import-claude")
    c.add_argument("project")
    c.add_argument("file")
    c.add_argument("--provider", required=True)
    c.add_argument("--stage")
    c.add_argument("--time", help="for a stream-json file, whose lines carry no time")
    return p


def _read(projects: list[str]) -> tuple[list[dict], list[str]]:
    entries, problems, seen, twice = [], [], set(), 0
    for folder in dict.fromkeys(map(_folder, projects)):
        file = ledger_file(folder)
        rows, bad = Ledger(file).read()
        for e in rows:
            # One call imported into two projects is one call. The id of a stage names no project, so those are never the same.
            key = (e["id"], str(folder) if e["id"].startswith("stage:") else "")
            twice += key in seen
            if key not in seen:
                seen.add(key)
                entries.append(e)
        problems += [f"{folder.name}: {x}" for x in bad] + ([] if file.exists() else [f"{folder.name}: no ledger, so nothing is known about its costs"])
    if twice:
        problems.append(f"{twice} call(s) are in the ledgers of several projects; each is counted once, for the project named first")
    return entries, problems


def main(argv=None) -> int:
    a = _parser().parse_args(argv)
    try:
        if a.command in ("show", "check"):
            prices = load_prices(a.prices) if a.prices else None
            entries, problems = _read(a.projects)
            if a.command == "show":
                s = summarize(entries, prices, problems)
                print(json.dumps(s, indent=2, ensure_ascii=False) if a.json else render(s))
                return 0
            ids = {e["id"] for e in entries}
            problems += [f"{e['job']}: {e['id']} says it repeats {e['retry_of']}, which is not in the ledger" for e in entries if e["retry_of"] and e["retry_of"] not in ids]
            problems += prices.old if prices else ()
            print("\n".join(problems) or f"{len(entries)} entries, no problem found")
            return 1 if problems else 0
        folder = _folder(a.project)
        ledger = Ledger(ledger_file(folder))
        if a.command == "record":
            fields = {k: v for k, v in vars(a).items() if k not in ("command", "project") and v is not None}
            print(f"recorded {ledger.add(**{'job': folder.name, **fields})['id']}")
            return 0
        found, problems = stage_entries(folder) if a.command == "import-stages" else claude_entries(
            Path(a.file), job=folder.name, stage=a.stage, provider=a.provider, at=a.time)
        new, known = ledger.add_new(found) if found else (0, 0)
        print("\n".join([f"{new} entries added, {known} were there already", *problems]))
        return 0
    except (CostError, OSError, LockTimeout) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")       # a console that cannot show a letter must not stop the command
    sys.exit(main())
