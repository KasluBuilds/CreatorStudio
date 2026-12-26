"""`python -B -m topic_sources collect --store DIR [--only ID ...] [--feeds FILE]`   asks the enabled sources (or exactly the named ones)
`python -B -m topic_sources health --store DIR [--feeds FILE] [--json]`          which source works, from what happened so far
`python -B -m topic_sources sources [--feeds FILE] [--json]`                     the registered sources
`python -B -m topic_sources schedule on --store DIR [--at HH:MM ...]`            Windows starts `collect` every day (12:00 and 20:00)
`python -B -m topic_sources schedule status [--json]`                            is it active, when did it last bring something
`python -B -m topic_sources schedule off`                                        no more daily collection; the store stays

Exit codes of collect: 0 every source that was asked answered with a list (or none was due), 1 some did not, 2 bad input or the store
cannot be used, 3 none did. health and sources: 0, or 2 for bad input.
schedule: 0, 1 when status finds a problem, 2 when it cannot be done."""
import argparse
import contextlib
import json
import sys
import traceback
from pathlib import Path

from .collect import collect, utc_now
from .health import WORKED, health
from . import schedule
from .registry import RegistryError, load_sources
from .store import Store, iso


def main(argv=None, **given) -> int:
    p = argparse.ArgumentParser(prog="topic_sources", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    c, h, s, d = (commands.add_parser(n) for n in ("collect", "health", "sources", "schedule"))
    for x in (c, h):
        x.add_argument("--store", required=True, metavar="DIR", help="the folder that remembers what was seen")
    c.add_argument("--only", nargs="+", action="extend", default=[], metavar="ID", help="ask exactly these, also when they are turned off")
    for x in (c, h, s):
        x.add_argument("--feeds", metavar="FILE", help="your own feeds: a JSON list with the fields of sources.json")
    c.add_argument("--log", metavar="FILE", help="write what would be printed into this file instead; the scheduled run has no window")
    d.add_argument("what", choices=("on", "status", "off"))
    d.add_argument("--store", metavar="DIR", help="for on: the folder that remembers what was seen")
    d.add_argument("--at", nargs="+", default=list(schedule.TIMES), metavar="HH:MM", help="for on: local times, every day")
    for x in (h, s, d):
        x.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if getattr(args, "log", None):
        if Path(args.log).suffix.casefold() == ".jsonl":
            p.error("--log would overwrite a file of the store")
        try:
            Path(args.log).parent.mkdir(parents=True, exist_ok=True)
            with open(args.log, "w", encoding="utf-8") as fh, contextlib.redirect_stdout(fh), contextlib.redirect_stderr(fh):
                print(f"started {iso(utc_now())}", flush=True)
                try:
                    code = _run(args, given)
                    print(f"finished {iso(utc_now())}, exit code {code}")
                    return code
                except Exception:  # noqa: BLE001 - without a window this file is the only place that can tell it
                    traceback.print_exc()
                    return 2
        except OSError:                          # nowhere to say it; the exit code is what is left
            return 2
    return _run(args, given)


def _schedule(args) -> int:
    if args.what == "on":
        if not args.store:
            raise RegistryError("schedule on needs --store DIR")
        found = schedule.turn_on(Path(args.store), args.at)
        print(f"on: every day at {' and '.join(args.at)}, next start {found['next']}, store {found['store']}")
        return 0
    if args.what == "off":
        print("off: the daily collection is removed; the store stays" if schedule.turn_off() else "there was no daily collection")
        return 0
    s = schedule.status()
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        for k in ("active", "next_start", "last_start", "last_finished", "last_success", "failed_sources", "unreadable_lines"):
            if k in s:
                print(f"{k:<15} {', '.join(s[k]) or 'none' if isinstance(s[k], list) else 'never' if s[k] is None else s[k]}")
        for x in s["problems"]:
            print(f"problem: {x}")
    return 1 if s["problems"] else 0


def _run(args, given) -> int:
    try:
        if args.command == "schedule":
            return _schedule(args)
        sources = load_sources(args.feeds)
        if args.command == "sources":
            print(json.dumps(sources, ensure_ascii=False, indent=2) if args.json else "\n".join(
                f"{x['id']:<22} {'on ' if x['enabled'] else 'off'} {x['access']:<24} {x['adapter']:<16} {x['address']}" for x in sources))
            return 0
        if args.command == "health":
            if not Path(args.store).is_dir():
                raise RegistryError("there is no such store folder")
            store = Store(args.store)
            states = health(store, sources)
            print(json.dumps(states, ensure_ascii=False, indent=2) if args.json else "\n".join(
                f"{i:<22} {x['state']:<15} last success {x['last_success'] or 'never':<21} {x['reason']}" for i, x in states.items()))
            if not args.json:
                runs = schedule.last_runs(store)
                done = runs["last_finished"]
                print(f"last finished run {done['finished_at'] if done else 'never'}, last run that brought something {runs['last_success'] or 'never'}")
            if store.broken_lines:
                print(f"note: {store.broken_lines} unreadable lines in the store were skipped", file=sys.stderr)
            return 0
        unknown = set(args.only) - {x["id"] for x in sources}
        if unknown:
            raise RegistryError(f"no such source: {', '.join(sorted(unknown))}")
        run = collect(Store(args.store), [x for x in sources if (x["id"] in args.only if args.only else x["enabled"])], **given)
    except (RegistryError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for i, x in run["sources"].items():
        print(f"{i:<22} {x['state']:<15} {x['items']:>4} items, {x['new_items']:>4} new   {x['reason']}")
    asked = [x["state"] in WORKED for x in run["sources"].values() if x["asked"]]
    return 0 if all(asked) else 1 if any(asked) else 3


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream:                               # pythonw has none
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
