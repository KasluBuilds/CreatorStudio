"""python -B -m creator_preferences --store FOLDER <command>

  ask                                                  the questions to ask about a finished video
  remark ASPECT less|more|right|on|off --used V --project P --by human:NAME [--note T]
  always ASPECT VALUE --by human:NAME [--project P]    an instruction: at once, everywhere or for one project
  accepted|rejected --used used.json --project P --by human:NAME [--note T]
  show [--project P]                                   what is preferred, and the feedback behind it
  profile [--json]                                     every preference: scope, origin, confidence, evidence, conflicts
  explain ASPECT                                       one of them in full, with all feedback and its history
  history [ASPECT]                                     what changed when
  confirm ASPECT --by human:NAME                       a learned rule is right: its age starts again
  reject ASPECT --by human:NAME                        a learned rule is wrong: the same feedback cannot bring it back
  limit ASPECT --project P --by human:NAME             what holds in general holds only for this project
  withdraw ID --by human:NAME                          take one entry back; it stays in the history
  export FILE                                          all entries as JSON; the readable profile if the name ends in .md
  erase --person human:NAME | --project P | --everything --yes"""
import argparse
import json
import sys
from pathlib import Path

from .aspects import ASPECTS
from .learn import preferences
from .profile import confirm, explain, history, limit, profile, reject, to_markdown
from .store import EVERYWHERE, PreferenceError, Store, check_place


def _value(text):
    return {"on": True, "off": False, "true": True, "false": False}[text.lower()] if text.lower() in ("on", "off", "true", "false") else float(text)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="creator_preferences", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", required=True)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("ask")
    c = {n: sub.add_parser(n) for n in ("remark", "always", "accepted", "rejected", "show", "withdraw", "export", "erase", "profile", "explain", "history", "confirm", "reject", "limit")}
    c["remark"].add_argument("aspect", choices=list(ASPECTS))
    c["remark"].add_argument("says", choices=["less", "more", "right", "on", "off"])
    c["remark"].add_argument("--used", required=True, type=_value, help="the value the judged video had")
    c["always"].add_argument("aspect", choices=list(ASPECTS))
    c["always"].add_argument("value", type=_value)
    for n in ("explain", "confirm", "reject", "limit"):
        c[n].add_argument("aspect", choices=list(ASPECTS))
    c["history"].add_argument("aspect", nargs="?", choices=list(ASPECTS))
    c["profile"].add_argument("--json", action="store_true")
    for n in ("remark", "always", "accepted", "rejected", "withdraw", "confirm", "reject", "limit"):
        c[n].add_argument("--by", required=True)
        c[n].add_argument("--note", default="")
    for n in ("remark", "accepted", "rejected", "limit"):
        c[n].add_argument("--project", required=True)
    for n in ("accepted", "rejected"):
        c[n].add_argument("--used", required=True, help="JSON: aspect -> value of the judged video")
    c["always"].add_argument("--project", default=EVERYWHERE)
    c["show"].add_argument("--project")
    c["withdraw"].add_argument("entry")
    c["export"].add_argument("file")
    g = c["erase"].add_mutually_exclusive_group(required=True)
    g.add_argument("--person")
    g.add_argument("--project")
    g.add_argument("--everything", action="store_true")
    c["erase"].add_argument("--yes", action="store_true")
    a = p.parse_args(argv)
    store = Store(a.store)
    try:
        if a.command == "ask":
            for x in ASPECTS.values():
                print(f"{x.key:15} {x.question}  ({'on, off' if x.switch else f'less = {x.less}, more = {x.more}, right'})")
        elif a.command == "remark":
            print(store.add(kind="remark", aspect=a.aspect, says=a.says, used=a.used, project=a.project, by=a.by, note=a.note)["id"])
        elif a.command == "always":
            print(store.add(kind="instruction", aspect=a.aspect, value=a.value, project=a.project, by=a.by, note=a.note)["id"])
        elif a.command in ("accepted", "rejected"):
            print(store.add(kind=a.command, used=json.loads(Path(a.used).read_text(encoding="utf-8-sig")), project=a.project, by=a.by, note=a.note)["id"])
            if a.command == "rejected":
                print("A rejected video alone teaches nothing. Say what was wrong: `ask` lists the questions.")
        elif a.command == "withdraw":
            store.add(kind="withdraw", entry=a.entry, by=a.by, note=a.note)
        elif a.command in ("confirm", "reject"):
            print({"confirm": confirm, "reject": reject}[a.command](store, a.aspect, by=a.by, note=a.note)["id"])
        elif a.command == "limit":
            print(limit(store, a.aspect, a.project, by=a.by, note=a.note)["id"])
        elif a.command == "profile":
            print(json.dumps([i.to_dict() for i in profile(store.valid())], ensure_ascii=False, indent=2) if a.json else to_markdown(store.entries()))
        elif a.command == "explain":
            print(explain(store.entries(), a.aspect))
        elif a.command == "history":
            print(json.dumps(history(store.entries(), a.aspect), ensure_ascii=False, indent=2))
        elif a.command == "show":
            for x in preferences(store.valid(), a.project):
                print(f"{x.aspect:15} {x.state:11} {'' if x.value is None else x.value}  {x.why}; from {', '.join(x.because) or 'nothing'}" +
                      (f"; against: {', '.join(x.against)}" if x.against else ""))
        elif a.command == "export":
            check_place(a.file)
            text = to_markdown(store.entries()) if a.file.lower().endswith(".md") else json.dumps({"entries": store.entries()}, ensure_ascii=False, indent=2)
            with open(a.file, "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
        elif not a.yes:
            print("Nothing was erased. This cannot be undone: add --yes.")
            return 1
        else:
            print(f"{store.erase(person=a.person, project=a.project, everything=a.everything)} entries erased")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
