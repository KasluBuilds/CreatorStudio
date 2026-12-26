"""Keeps results and settings together: a finished stage whose settings changed is done again, and a deliverable that no longer
belongs to a finished stage is moved out of the delivery folders. Nothing is deleted."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from creator_state import schema, util
from creator_state.project import Project

from .config import ProductionConfig
from .errors import ConfigError

USED = "production_used.json"
SUPERSEDED = "superseded"
# The settings each stage reads. Together they name every setting (test_production checks that).
READS = {"understand": ("language", "speech_engines", "whisper_model", "transcripts", "dialogue_sources"),
         "research": ("research_topic", "research_questions", "research_forms", "research_also", "research_search", "research_package", "audience"),
         "creative_plan": ("central_idea", "audience_promise", "judged_by", "annotations", "dna_store", "width", "height", "outline", "references"),
         "asset_acquisition": ("asset_library", "asset_attestations", "external_assets", "private_terms"),
         "plan_validation": ("captions", "backend", "preferences"),
         "resolve_assembly": ("resolve_project", "resolve_create_project", "resolve_output_dir"),
         "review_iteration": ("max_qc_rounds",),
         "short_form": ("shorts", "people_model"),
         "completion": ("prices",)}
FILES = ("speech_engines", "transcripts", "annotations", "asset_attestations", "outline", "preferences", "prices", "people_model", "research_package")
DELIVERIES = (("long_form_delivery", ("final_exports/long_form.mp4", "final_exports/delivery.json", "final_exports/platform_checks.json")),
              ("short_form", ("short_form",)), ("completion", ("REPORT.md",)))


def _hash(p: Path) -> str | None:
    """A folder is a preferences store or a research package: each has one file that says what it holds."""
    if p.is_dir():
        p = next((p / n for n in ("feedback.jsonl", "package.json") if (p / n).is_file()), p)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def _print_of(cfg: ProductionConfig, stage: str) -> dict:
    """The values a stage reads; for settings that name a file, also the file's content."""
    data = cfg.to_dict()
    out = {}
    for name in READS[stage]:
        if name == "audience" and stage == "research" and cfg.research_package:
            continue                            # a finished package was written for the audience it names
        value = data[name]
        if name in FILES and value:
            paths = value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value]
            value = [value, [_hash(Path(p)) for p in paths]]
        out[name] = value
    return json.loads(json.dumps(out))


def _load(project: Project) -> dict:
    p = project.dir / USED
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and all(isinstance(v, dict) for v in data.values()):
            return data
    except ValueError:
        pass
    raise ConfigError(f"{USED} is damaged; delete it (then reopen by hand every finished stage whose settings you changed)")


def _same(before, now, name: str) -> bool:
    """A named file that has disappeared is no change: its content was already used and nothing better is known."""
    if before == now:
        return True
    if name not in FILES or not (isinstance(before, list) and isinstance(now, list) and before and now) or before[0] != now[0]:
        return False
    return all(b == n or n is None for b, n in zip(before[1], now[1]))


def remember(project: Project, cfg: ProductionConfig, stage: str) -> None:
    """Called before the stage runs, so that neither a crash nor a file saved meanwhile can hide a change."""
    if stage in READS:
        util.atomic_write_text(project.dir / USED, util.pretty_json({**_load(project), stage: _print_of(cfg, stage)}))


def reopen_changed(project: Project, cfg: ProductionConfig) -> str | None:
    """Reopen the earliest finished stage whose settings are not the ones it was done with. Returns what was reopened and why."""
    used, state = _load(project), project.load_state()["stages"]
    usual = ProductionConfig()                  # a setting that did not exist when the stage was done had its usual value
    for stage in schema.STAGE_IDS:
        if stage not in used or state[stage]["status"] not in schema.DONE_STATUSES:
            continue
        now = _print_of(cfg, stage)
        before = _print_of(usual, stage) | used[stage]
        names = [n for n in now if not _same(before[n], now[n], n)]
        if names:
            why = f"settings changed since this stage was finished: {', '.join(names)}"
            project.reopen_stage(stage, why)
            return f"{stage}: {why}"
    return None


def set_aside(project: Project) -> list[str]:
    """Move deliverables of stages that are no longer finished to superseded/<time>/, so that the delivery folders never show an
    old video as the current one."""
    state, moved = project.load_state()["stages"], []
    target = None
    for stage, names in DELIVERIES:
        if state[stage]["status"] in schema.DONE_STATUSES:
            continue
        for name in names:
            src = project.dir / name
            if not src.exists() or (src.is_dir() and not any(src.iterdir())):
                continue
            if target is None:
                stamp = util.utcnow().replace(":", "").replace("-", "")
                n = 0
                while (target := project.dir / SUPERSEDED / (stamp + (f"-{n}" if n else ""))).exists():
                    n += 1
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            src.replace(target / name)
            moved.append(name)
    if moved:
        project.log.event("production.superseded", f"moved to {target.relative_to(project.dir).as_posix()}: {', '.join(moved)}")
    return moved
