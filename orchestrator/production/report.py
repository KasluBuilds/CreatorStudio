"""The project report for the creator: what was delivered, what was decided and what needs a look. Facts from files only."""
from __future__ import annotations

import json

from .context import Context


def render_report(ctx: Context) -> str:
    state = ctx.project.load_state()
    lines = [f"# {state['title']}", "", f"Backend: {ctx.cfg.backend}" + (
        " (rendered with ffmpeg; no DaVinci Resolve timeline exists)" if ctx.cfg.backend == "local" else ""), "", "## Stages", ""]
    for sid in state["stage_order"]:
        st = state["stages"][sid]
        if sid != "completion":     # still running while this is written
            lines.append(f"- **{sid}** ({st['status']}): {st['summary'] or st['skip_reason']}")
    if (ctx.dir / "final_exports/delivery.json").exists():
        d = ctx.read_json("final_exports/delivery.json")
        lines += ["", "## Long form", "", f"- `{d['file']}`"]
        if d["credits_for_the_description"]:
            lines += ["- Credits that must appear in the description:", "", d["credits_for_the_description"]]
    if state["stages"]["short_form"]["status"] == "completed":
        idx = ctx.read_json("short_form/shorts.json")
        lines += ["", "## Shorts", ""] + ([f"- `{m['file']}`" for m in idx["delivered"]] or ["- none delivered"])
        lines += [f"- {f['concept_id']} not delivered: {f['reason']}" for f in idx["failed"]]
    warnings = []
    for raw in ctx.project.log.jsonl.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(raw)
        except ValueError:      # a line cut off by a crash
            continue
        if e.get("kind") == "production.warning":
            warnings.append(e)
    if warnings:
        lines += ["", "## Needs a look", ""] + list(dict.fromkeys(f"- {w.get('message')}" for w in warnings))
    lines += ["", "Automatic checks do not judge whether the story, the jokes or the promise work. Watch the video before publishing.", ""]
    return "\n".join(lines)
