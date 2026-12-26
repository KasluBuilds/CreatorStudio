"""Command line for producing a video.

    python -B -m production start <footage folder> [--title T] [--set key=value ...]   check and catalogue footage, write settings, run
          --quick: read only the headers instead of playing every recording through    --research <folder>: take over a finished research package and its settings
          --anyway: go on with a main recording that the check refuses
    python -B -m production run <slug> [--until STAGE]                                 continue where the project stopped
    python -B -m production set <slug> key=value ...                                   change production.json
    python -B -m production attribute <slug> --all --by human:<name>                   state that the creator is speaking
    python -B -m production status <slug>

Exit codes: 0 finished (or stopped where asked), 2 needs input from a person, 1 failed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from creator_state import ingest, schema, util
from creator_state.project import Project, StateError
from media_analysis import pipeline as analysis

from . import material
from .config import ProductionConfig, load, save
from .errors import ConfigError, NeedsInput
from .runner import RunResult, run

STUDIO = Path(__file__).resolve().parents[2]
WHO = {"creator": "the creator", "other": "somebody else"}
FOOTAGE_CHECK = "analysis/footage_check.json"
EXIT = {"completed": 0, "stopped": 0, "needs_input": 2, "failed": 1}


def _value(text: str):
    """JSON when it is JSON (true, 1080, ["a.mp4"]), otherwise the text itself."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _settings(pairs: list[str], base: ProductionConfig) -> ProductionConfig:
    data = base.to_dict()
    for p in pairs:
        key, eq, text = p.partition("=")
        if not eq:
            raise ConfigError(f"{p!r} is not key=value")
        data[key] = _value(text)
        if key in ("research_package", "references") and isinstance(data[key], str):
            data[key] = str(Path(data[key]).resolve())          # the next command may run in another folder
    return ProductionConfig.from_dict(data)


def _from_package(folder: str) -> ProductionConfig:
    """The settings a research package hands over: topic, questions, audience, outline and the package itself. The package is checked first."""
    from .stages import research_package
    f = Path(folder).resolve()
    package, _ = research_package(f)
    return ProductionConfig.from_dict(package["settings"] | {"research_package": str(f), "outline": str(f / "outline.json")})


def attribute(project: Project, by: str, *, names=None, start_s=None, end_s=None, identity: str = "creator") -> tuple[list[str], list[str]]:
    """Record a named person's statement about who speaks. Reopens `understand` when it was finished, because everything
    after it depends on who is speaking. Returns the names of the recordings the statement covers, and the earlier statements
    that said something else and are replaced by it."""
    from speaker_attribution import Identity
    if not by.startswith("human:") or not by.split(":", 1)[1].strip():
        raise ConfigError("--by must be human:<name>: only a person can say who is speaking")
    chosen, _ = material.dialogue_items(project, load(project.dir))
    if names:
        named = {n: material.pick(chosen, n, "--file") for n in names}
        missing = sorted(n for n, i in named.items() if i is None)
        if missing:
            raise ConfigError(f"not a dialogue source: {', '.join(missing)}")
        wanted = {i["id"] for i in named.values()}
        chosen = [i for i in chosen if i["id"] in wanted]
    if start_s is not None and start_s < 0 or None not in (start_s, end_s) and start_s >= end_s:
        raise ConfigError("--from must be 0 or more and smaller than --to")
    for i in chosen:
        length = (i["container"] or {}).get("duration_seconds")
        if length is None and end_s is None:
            raise ConfigError(f"{material.label(i)}: the duration is unknown; give --from and --to")
        if length is not None and max(start_s or 0.0, 0.0 if end_s is None else end_s - 1.0) >= length:
            raise ConfigError(f"{material.label(i)} is only {length} s long")
    if project.load_state()["stages"]["understand"]["status"] in schema.DONE_STATUSES:
        project.reopen_stage("understand", f"speaker statement by {by}")
    store = analysis.attribution_store(project)
    kind = Identity.CREATOR if identity == "creator" else Identity.OTHER_IDENTIFIED
    replaced = []
    for i in chosen:
        end = end_s if end_s is not None else (i["container"] or {}).get("duration_seconds")
        a, b = float(start_s or 0.0), float(end)
        earlier = [e for _, e in store.all_evidence()
                   if e.media_id == i["id"] and e.scope == "span" and min(e.end_s, b) > max(e.start_s, a)]
        edges = sorted({a, b} | {t for e in earlier for t in (e.start_s, e.end_s) if a < t < b})
        for x, y in zip(edges, edges[1:]):
            before = material.speaker_of(store, i["id"], x, y)[0]
            if before and before != identity:
                replaced.append(f"{material.label(i)} {x:.1f}-{y:.1f} s: was {WHO[before]}, is now {WHO[identity]}")
        call = store.human_correct_span if earlier else store.human_confirm_span
        call(i["id"], a, b, kind, by, "statement given to the production command",
             person_id=None if identity == "creator" else "other-1")
    return [material.label(i) for i in chosen], replaced


def _print(res: RunResult, project: Project, out) -> int:
    for s in res.completed:
        st = project.load_state()["stages"][s]
        print(f"  {st['status']:<10} {s}: {st['summary'] or st['skip_reason']}", file=out)
    print(f"{res.status.replace('_', ' ')}" + (f" at {res.stage}" if res.stage else "") + (f" [{res.code}]" if res.code else ""), file=out)
    if res.message:
        print(f"  {res.message}", file=out)
    for d in res.details:
        print(f"  - {d}", file=out)
    if res.how:
        print(f"  next: {res.how}", file=out)
    return EXIT[res.status]


def check_footage(folder: Path, quick: bool, cfg: ProductionConfig, out):
    """(report, may go on). Damage is found here, before hours of work, and not in the finished video. Only a recording that would carry
    the story stops the start; a broken file beside it is named and stays unused."""
    from upload_checks import check_folder
    report = check_folder(folder, decode=not quick)
    for name, p in _found(report):
        print(f"  {p.level}: {name}{p.message}" + (f"\n    {p.what_to_do}" if p.what_to_do else ""), file=out)
    named = {n.replace("\\", "/") for n in cfg.dialogue_sources}

    def carries(f) -> bool:
        place = f.name.replace("\\", "/")
        if named:
            return place in named or place.rsplit("/", 1)[-1] in named
        return f.kind == "video" and (f.verdict == "unknown" or "width" in f.facts and "sample_rate" in f.facts)
    main = [f for f in report.files if carries(f)]
    missing = named - {x for f in report.files for x in (f.name.replace("\\", "/"), f.name.replace("\\", "/").rsplit("/", 1)[-1])}
    if missing:
        raise ConfigError(f"dialogue_sources names files that are not in the footage folder: {', '.join(sorted(missing))}")
    return report, bool(main) and all(f.verdict != "refused" for f in main)


def _found(report) -> list:
    return [("", p) for p in report.problems] + [(f"{f.name}: ", p) for f in report.files for p in f.problems]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="production", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(STUDIO), help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("start")
    p.add_argument("folder")
    p.add_argument("--project")
    p.add_argument("--title")
    p.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    p.add_argument("--research", metavar="FOLDER", help="a finished research package; --set still wins")
    p.add_argument("--quick", action="store_true", help="check only the headers of the recordings")
    p.add_argument("--anyway", action="store_true", help="go on although the check refuses a main recording")
    p.add_argument("--no-run", action="store_true", help="catalogue and configure only")
    p = sub.add_parser("run")
    p.add_argument("slug")
    p.add_argument("--until", choices=schema.STAGE_IDS)
    p = sub.add_parser("set")
    p.add_argument("slug")
    p.add_argument("pairs", nargs="+", metavar="KEY=VALUE")
    p = sub.add_parser("attribute")
    p.add_argument("slug")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--all", action="store_true", help="every dialogue recording")
    who.add_argument("--file", nargs="+", help="media file name(s)")
    p.add_argument("--by", required=True, metavar="human:<name>")
    p.add_argument("--other", action="store_true", help="someone other than the creator is speaking")
    p.add_argument("--from", dest="start", type=float)
    p.add_argument("--to", dest="end", type=float)
    p = sub.add_parser("status")
    p.add_argument("slug")
    return ap


def main(argv=None, out=None, services=None) -> int:
    out = out or sys.stdout
    a = parser().parse_args(argv)
    root = Path(a.root)
    try:
        if a.cmd == "start":
            cfg = _settings(a.set, _from_package(a.research) if a.research else ProductionConfig())      # refuse a bad setting before anything is created
            if cfg.research_package and not a.research:
                _from_package(cfg.research_package)
            checked, usable = check_footage(ingest.resolve_source(root, a.folder), a.quick, cfg, out)
            if not usable and not a.anyway:
                print("needs input [FOOTAGE_REFUSED]\n  nothing was catalogued\n  next: correct the files named above, or add --anyway to go on with them", file=out)
                return 2
            info = ingest.ingest(root, a.folder, project_slug=a.project, title=a.title)
            project = Project(info["project_dir"])
            save(project.dir, cfg)
            util.atomic_write_text(project.dir / FOOTAGE_CHECK, util.pretty_json(checked.to_dict()))
            if a.quick:
                project.log.event("production.warning", "footage check: only the headers were read (--quick), so damage inside a recording was not looked for", "WARN", stage="ingest")
            for name, p in _found(checked):
                if p.code == "JUST_CHANGED":            # true at the start only
                    continue
                project.log.event("production.warning", f"footage check, {p.level}: {name}{p.message}", "WARN", stage="ingest")
            print(f"project {info['project']}: {info['items']} file(s) catalogued", file=out)
            return 0 if a.no_run else _print(run(project, services=services), project, out)
        project = Project(root / "Projects" / a.slug)
        project.load_state()
        if a.cmd == "run":
            return _print(run(project, services=services, until=a.until), project, out)
        if a.cmd == "set":
            save(project.dir, _settings(a.pairs, load(project.dir)))
            print("saved. The next run does the finished stages that read a changed setting again.", file=out)
            return 0
        if a.cmd == "attribute":
            names, replaced = attribute(project, a.by, names=a.file, start_s=a.start, end_s=a.end, identity="other" if a.other else "creator")
            print(f"recorded for {', '.join(names)}", file=out)
            for line in replaced:
                print(f"  replaces an earlier statement: {line}", file=out)
            return 0
        state = project.load_state()
        for sid in state["stage_order"]:
            st = state["stages"][sid]
            print(f"  {st['status']:<12} {sid}: {st['summary'] or st['skip_reason'] or ''}", file=out)
        for e in state["errors"]:
            if not e["resolved"]:
                print(f"  open: {e['message']}", file=out)
        return 0
    except (ConfigError, StateError, ingest.IngestError) as exc:
        print(f"error: {exc}", file=out)
        return 1
    except NeedsInput as exc:
        print(f"needs input: {exc}\n  next: {exc.how}", file=out)
        return 2
