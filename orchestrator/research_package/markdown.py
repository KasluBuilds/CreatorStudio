"""The package for a person to read. Text from outside is escaped, so a page cannot add headings or links."""
from __future__ import annotations

from typing import Mapping

from research.safety import md_code, md_escape as e


MOST = 20                               # differences
SHOWN = 5                               # weaker matches per question; package.json has all


def _basis(x: Mapping) -> str:
    return f" (SUGGESTION, from {', '.join(x['based_on'])})"


def _claim(c: Mapping, s: Mapping) -> list[str]:
    who = ", ".join(s["authors"][:3]) or s["publisher"] or s["site"]
    out = [f"- **{c['id']}** \"{e(c['text'], 1200)}\" (QUOTATION)",
           f"  - {e(s['title'])}; {e(who, 300)}; {s['kind']}; {s['dated']}; read {s['retrieved_on']}; {md_code(c['url'])}",
           f"  - confidence {c['confidence']['level']}: {e(c['confidence']['reason'], 600)}"]
    return out + ([f"  - DIFFERS from {', '.join(c['differs_from'])}"] if c["differs_from"] else [])


def to_markdown(p: Mapping) -> str:
    choice, fresh = p["choice"], p["freshness"]
    sources, claims = {s["id"]: s for s in p["sources"]}, p["claims"]
    out = [f"# {e(p['topic']['title'])}", "", f"> {p['note']}", "",
           f"- Chosen by {e(choice['chosen_by'])}" + (f" on {e(choice['chosen_at'])}" if choice["chosen_at"] else ""),
           f"- Angle: {e(choice['angle'], 400) or 'not given'}", f"- Audience: {e(choice['audience'], 400) or 'not given'}"]
    out += [f"- Central idea: {e(choice['central_idea'], 400)}"] if choice["central_idea"] else []
    out += [f"- Made on {fresh['made_on']}, renew on {fresh['renew_on']}. {e(fresh['text'], 300)}"]
    for name in ("newest", "oldest"):
        x = fresh[f"{name}_source"]
        out += [f"- {name.capitalize()} quoted source: {sources[x['source']]['dated']}, {e(sources[x['source']]['title'])}"] if x else []
    out += ["", "## Why now", ""]
    out += [f"- {e(x['text'], 700)} (ANALYSIS by {e(x['by'])}{'; ' + x['age'] if x.get('age') else ''})" for x in p["why_now"]]
    out += ["", "## What the sources say", ""]
    shown: set[str] = set()
    for q in p["questions"]:
        mine = [c for c in claims if q["id"] in c["questions"]]
        out += [f"### {q['id']}: {e(q['text'], 400)}", ""]
        key = [c for c in mine if q["id"] in c["key_for"]]
        for c in key:
            out += [f"- {c['id']}, quoted above"] if c["id"] in shown else _claim(c, sources[c["source"]])
            shown.add(c["id"])
        out += [] if key else ["No source that was read has a matching sentence." if not mine else "No quote states what is asked."]
        rest = [c for c in mine if c not in key]
        out += ["", "Weaker matches, probably beside the question:", ""] if rest else []
        out += [f"- {c['id']} \"{e(c['text'], 1200)}\" (QUOTATION; {e(sources[c['source']]['title'])}, {c['dated']}, {md_code(c['url'])})"
                for c in rest[:SHOWN]]
        out += ([f"- {len(rest) - SHOWN} more in research/report.md"] if len(rest) > SHOWN else []) + [""]
    if p["conflicts"]:
        out += ["## Where the sources differ", ""]
        for d in p["conflicts"][:MOST]:
            out.append(f"- {e(d['text'], 500)} (ANALYSIS)")
            out += [f"  - {x['claim']}, {e(sources[x['source']]['title'])}, {x['dated']}: \"{e(x['quote'], 1200)}\"" for x in d["sides"]]
        out += [f"- {len(p['conflicts']) - MOST} more in package.json"] if len(p["conflicts"]) > MOST else []
        out.append("")
    for title, part in (("Not known", "unknowns"), ("Context", "context")):
        out += [f"## {title}", "", *(f"- {e(x['text'], 700)} (ANALYSIS)" for x in p[part]), ""]
    for title, part in (("Directions for the story", "directions"), ("Pictures", "visuals"), ("Risks and sensitive points", "risks")):
        out += [f"## {title}", ""]
        out += [f"- {e(x['text'], 600)}{_basis(x)}" + (f"; words found: {e(', '.join(x['words']))}" if x.get("words") else "") for x in p[part]]
        out += (["None found."] if not p[part] else []) + (["", "Found by lists of words. No hit is no clearance."] if part == "risks" else []) + [""]
    out += ["## Sources", ""]
    for name in ("primary", "supporting"):
        out += [f"**{name.capitalize()}**", ""]
        group = [s for s in p["sources"] if s["id"] in p["source_groups"][name]]
        out += [f"- {s['id']}: {e(s['title'])}, {s['kind']} ({e(s['kind_reason'], 300)}), {md_code(s['url'])}" for s in group]
        out += ([] if p["source_groups"][name] else ["None."]) + [""]
    return "\n".join([*out, e(p["source_groups"]["note"], 400), ""])


def points_markdown(p: Mapping) -> str:
    claims, sources = {c["id"]: c for c in p["claims"]}, {s["id"]: s for s in p["sources"]}
    out = [f"# {e(p['topic']['title'])}: talking points", "",
           "> What to cover, with which evidence. Say it in your own words: nothing here is a line to read out.", ""]
    for n, t in enumerate(p["talking_points"], 1):
        out += [f"## {n}. {e(t['question'], 400)}", "", *(f"- {e(x['text'], 600)}{_basis(x)}" for x in t["cover"])]
        out += [f"- Evidence {i} ({claims[i]['confidence']['level']}): \"{e(claims[i]['text'], 1200)}\" "
                f"({e(sources[claims[i]['source']]['title'])}, {claims[i]['dated']})"
                for i in t["evidence"]]
        out += [*(f"- Only you can add: {e(x, 400)}" for x in t["only_you"]), ""]
    return "\n".join(out)


def visuals_markdown(p: Mapping) -> str:
    out = [f"# {e(p['topic']['title'])}: pictures", ""]
    for q in p["questions"]:
        out += [f"## {e(q['text'], 400)}", "", *(f"- [ ] {e(v['text'], 600)}{_basis(v)}" for v in p["visuals"] if v["question"] == q["id"]), ""]
    return "\n".join(out)
