"""The project report for the creator: what was delivered, what was decided and what needs a look. Facts from files only."""
from __future__ import annotations

import json
from datetime import datetime

from . import material as M
from .context import Context

ASKED = 10
LONG_PAUSE_S = 3.0          # a pause that long is worth a look, also when there was a reason to keep it


def _clock(frame: int, rate: float) -> str:
    t = frame / rate
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _edit_lines(ctx: Context, state: dict) -> list[str]:
    """What the edit did to the recording, with the reason and the place in the original for every cut."""
    if state["stages"]["plan_validation"]["status"] != "completed":
        return []
    d, plan = ctx.read_json("edit_plans/edit_decisions.json"), ctx.read_json("edit_plans/plan-v1.json")
    rates = {x["source_id"]: x["frame_rate"]["num"] / x["frame_rate"]["den"] for x in plan["sources"]}
    names = {i["id"]: M.label(i) for i in M.items(ctx.project)}

    def where(x) -> str:
        sid = x.get("source_id")
        if sid not in rates or x.get("source_in") is None:
            return ""
        return f" ({names[sid]} {_clock(x['source_in'], rates[sid])}-{_clock(x['source_out'], rates[sid])})"
    st = d["stats"]
    out = ["", "## What the edit did", "",
           f"- Length {st['total_duration_s']:.1f} s; {st['silence_tightened_s']:.1f} s of silence, {st['speech_removed_s']:.1f} s of "
           f"repeated speech and {st['speech_left_out_s']:.1f} s of other speech left out"]
    out += [f"- {x['action']}: {x['reason']}{where(x)}" for x in d["decisions"]
            if x["action"] not in ("placed", "kept", "skipped", "estimated")]
    out += [f"- a pause of {(x['source_out'] - x['source_in']) / rates[x['source_id']]:.0f} s stays: {x['reason']}{where(x)}" for x in d["decisions"]
            if (x["kind"], x["action"]) == ("pause", "kept") and x["source_id"] in rates
            and (x["source_out"] - x["source_in"]) / rates[x["source_id"]] >= LONG_PAUSE_S]
    if state["stages"]["review_iteration"]["status"] == "completed":        # a correction may have made a newer version
        plan = ctx.read_json("edit_plans/plan-final.json")
    used: dict = {}
    for x in plan["segments"]:
        if x["source_id"] in rates and x["source_in"] is not None:
            used.setdefault(x["source_id"], []).append((x["source_in"], x["source_out"]))
    repeats = [(x["source_id"], x["source_in"], x["source_out"]) for x in d["decisions"]
               if x["action"] == "cut" and x.get("source_in") is not None]          # named above, with its reason
    unused = []
    for sid, rows in M.frame_transcript(ctx.project, ctx.cfg, M.inventory(ctx.project, ctx.cfg)).items():
        for r in rows:
            a, b = r["start_frame"], r["end_frame"]
            if any(s == sid and min(b, y) - max(a, x) >= 0.5 * (b - a) for s, x, y in repeats):
                continue
            if r["speaker"] == "creator" and sum(max(0, min(b, y) - max(a, x)) for x, y in used.get(sid, ())) < 0.5 * (b - a):
                unused.append(f"- \"{r['text']}\"{where({'source_id': sid, 'source_in': a, 'source_out': b})}")
    if any(x["action"] == "estimated" for x in d["decisions"]):
        out.append("- Caption times inside a line are estimated from the text length: the transcript has no word times")
    if unused:
        out += ["", "Said by the creator, but not in the video:", ""] + unused
    if d["suggestions"]:
        out += ["", "Not done, only suggested:", ""] + [f"- {x['reason']}{where(x)}" for x in d["suggestions"]]
    return out


def _check_lines(ctx: Context, state: dict) -> list[str]:
    if state["stages"]["long_form_delivery"]["status"] != "completed":
        return []
    q = ctx.read_json("qc/final_qc.json")
    out = ["", "## Quality control of the long form", "", f"- Verdict: {q['verdict']} (details: `qc/final_qc.md`)"]
    out += [f"- {i['severity']}, {i['timecode'] or 'whole file'}: {i['evidence']}" for i in q["issues"]]
    return out + ["", "Only a person can judge:", ""] + [f"- [ ] {h}" for h in q["human_review"]]


def _story_lines(ctx: Context, state: dict) -> list[str]:
    if state["stages"]["creative_plan"]["status"] != "completed" or not (ctx.dir / "analysis/story_signals.json").exists():
        return []
    ask = ctx.read_json("analysis/story_signals.json")["ask"]
    out = ["", "## Story", "", "- What word rules noticed in the transcript: `analysis/story_signals.md` (rules, not judgement)"]
    if ctx.cfg.references and (ctx.dir / "analysis/reference_notes.md").exists():
        out += ["- What measured reference videos suggest, and the pace of the draft beside them: `analysis/reference_notes.md` (not applied)"]
    out += [f"- [ ] {x}" for x in ask[:ASKED]]
    return out + ([f"- {len(ask) - ASKED} more question(s) are in that file"] if len(ask) > ASKED else [])


def _research_lines(ctx: Context, state: dict) -> list[str]:
    if state["stages"]["research"]["status"] != "completed":
        return []
    r = ctx.read_json("research/report.json")
    n = sum(len(q["quotes"]) for q in r["questions"])
    return ["", "## Research", "", f"- {n} quote(s) from {len(r['sources'])} source(s): `research/report.md`. Nobody has checked them; {len(r['to_check'])} point(s) to check are listed there"] + (
        _package_lines(ctx) if ctx.cfg.research_package else [])


def _package_lines(ctx: Context) -> list[str]:
    risks = [x["rule"] for x in ctx.read_json("research/package.json")["risks"]]
    return ["- What to cover, and what is not known: `research/talking_points.md`, `research/package.md`" +
            (f". Take care, words about these were found: {', '.join(risks)}" if risks else ""),
            "- Sources to name in the description of the video: `research/sources.txt`"]


def _cost_lines(ctx: Context) -> list[str]:
    t = ctx.read_json("costs/summary.json")["total"]
    amount = lambda v: f"{v:.2f}" if v == 0 or v >= 0.01 else "less than 0.01"
    money = [f"{what} {'at least ' if unknown else ''}{amount(value)} {cur}" for what, sums, unknown in (
        ("estimated", t["estimated"], t["unknown"]), ("charged by providers", t["charged"], t["charge_not_reported"])) for cur, value in sums.items()]
    out = ["", "## Cost", "", "- " + ("; ".join(money) or "no amount is known: there is no price for the work done and no provider reported a charge") + " (details: `costs/summary.txt`)"]
    return out + ([f"- Not in the estimate: {'; '.join(sorted({u['what'] for u in t['unknown']}))}"] if t["unknown"] else [])


def _feedback_lines(ctx: Context, state: dict) -> list[str]:
    """Which settings came from earlier feedback, and what the creator can answer about this video."""
    out, left = [], []
    for target in ("editor", "shorts"):
        p = f"edit_plans/preferences-{target}.json"
        stage = "plan_validation" if target == "editor" else "short_form"
        if ctx.cfg.preferences and state["stages"][stage]["status"] == "completed" and (ctx.dir / p).exists():
            saved = ctx.read_json(p)
            out += [f"- {c['aspect']}: {c['before']} -> {c['after']}, because {c['why']} (feedback {', '.join(c['because'])})" for c in saved["changes"]]
            left += [f"- not used, {x}" for x in saved["left_alone"] if f"- not used, {x}" not in left]
    out += left
    if out:
        out = ["", "## Settings that follow your earlier feedback", ""] + out
    return out + (["", "Tell the system what you think of this video: `python -B -m creator_preferences --store <folder> ask`"] if ctx.cfg.preferences else [])


def _events(ctx: Context) -> list[dict]:
    out = []
    for raw in ctx.project.log.jsonl.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(raw))
        except ValueError:      # a line cut off by a crash
            pass
    return out


def _durations(events: list[dict]) -> dict[str, float]:
    """Seconds of the latest finished attempt of every stage, from the log's own times."""
    begun, out = {}, {}
    for e in events:
        try:
            at = datetime.fromisoformat(e["ts"].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError):
            continue
        if e.get("kind") in ("stage.started", "stage.resumed"):
            begun[e.get("stage")] = at
        elif e.get("kind") == "stage.completed" and e.get("stage") in begun:
            out[e["stage"]] = (at - begun[e["stage"]]).total_seconds()
        elif e.get("kind") == "stage.skipped":
            out.pop(e.get("stage"), None)
    return out


def _took(seconds: float | None) -> str:
    if seconds is None:
        return ""
    return f", {seconds:.0f} s" if seconds < 90 else f", {seconds / 60:.0f} min"


def render_report(ctx: Context) -> str:
    state, events = ctx.project.load_state(), _events(ctx)
    took = _durations(events)
    built = state["stages"]["resolve_assembly"]["status"] == "completed"       # from the record, not from the settings
    lines = [f"# {state['title']}", "", "Backend: " + ("resolve (timeline built and rendered in DaVinci Resolve)" if built else
                                                       "local (rendered with ffmpeg; no DaVinci Resolve timeline exists)"),
             "", "## Stages", ""]
    for sid in state["stage_order"]:
        st = state["stages"][sid]
        if sid != "completion":     # still running while this is written
            lines.append(f"- **{sid}** ({st['status']}{_took(took.get(sid))}): {st['summary'] or st['skip_reason']}")
    if (ctx.dir / "final_exports/delivery.json").exists():
        d = ctx.read_json("final_exports/delivery.json")
        lines += ["", "## Long form", "", f"- `{d['file']}`"]
        if d["credits_for_the_description"]:
            lines += ["- Credits that must appear in the description:", "", d["credits_for_the_description"]]
    lines += _edit_lines(ctx, state) + _story_lines(ctx, state) + _research_lines(ctx, state) + _check_lines(ctx, state)
    if state["stages"]["short_form"]["status"] == "completed":
        idx = ctx.read_json("short_form/shorts.json")
        lines += ["", "## Shorts", ""] + ([f"- `{m['file']}`" for m in idx["delivered"]] or ["- none delivered"])
        lines += [f"- {f['concept_id']} not delivered: {f['reason']}" for f in idx["failed"]]
        lines += [f"- idea {x['concept_id']} was not used: " + "; ".join(y["message"] for y in x["reasons"])
                  for x in idx["derivation"]["rejected"]]
    warnings: dict[str, list] = {}      # per stage, only from its latest attempt
    for e in events:
        if e.get("kind") in ("stage.started", "stage.resumed"):
            warnings[e.get("stage")] = []
        elif e.get("kind") == "production.warning":
            warnings.setdefault(e.get("stage"), []).append(e["message"])
    texts = list(dict.fromkeys(f"- {m}" for sid in state["stage_order"] for m in warnings.get(sid, [])))
    if texts:
        lines += ["", "## Needs a look", ""] + texts
    lines += _cost_lines(ctx) + _feedback_lines(ctx, state)
    lines += ["", "Watch the video before publishing. No automatic check replaces that.", ""]
    return "\n".join(lines)
