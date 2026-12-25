"""`python -B -m topic_sources collect --store DIR [--only ID ...] [--feeds FILE]`   asks the enabled sources (or exactly the named ones)
`python -B -m topic_sources health --store DIR [--feeds FILE] [--json]`          which source works, from what happened so far
`python -B -m topic_sources sources [--feeds FILE] [--json]`                     the registered sources

Exit codes of collect: 0 every source that was asked answered with a list (or none was due), 1 some did not, 2 bad input or the store
cannot be used, 3 none did. health and sources: 0, or 2 for bad input."""
import argparse
import json
import sys
from pathlib import Path

from .collect import collect
from .health import WORKED, health
from .registry import RegistryError, load_sources
from .store import Store


def main(argv=None, **given) -> int:
    p = argparse.ArgumentParser(prog="topic_sources", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    c, h, s = (commands.add_parser(n) for n in ("collect", "health", "sources"))
    for x in (c, h):
        x.add_argument("--store", required=True, metavar="DIR", help="the folder that remembers what was seen")
    c.add_argument("--only", nargs="+", action="extend", default=[], metavar="ID", help="ask exactly these, also when they are turned off")
    for x in (c, h, s):
        x.add_argument("--feeds", metavar="FILE", help="your own feeds: a JSON list with the fields of sources.json")
    for x in (h, s):
        x.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    try:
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
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
