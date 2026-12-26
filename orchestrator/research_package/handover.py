"""What the next steps take over: outline, talking points, list of pictures, sources for the description, settings for `production`."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping

from outline import Outline, build_outline
from research_providers.providers import QueryRejected, topic_words

from . import suggest


def outline_of(package: Mapping, reading: Mapping) -> Outline:
    """Questions are the person's. Only the key quotes of the package go in."""
    ids = {c["id"]: c for c in package["claims"] if c["key_for"]}
    raw = {s["id"]: s for s in reading["statements"]}
    kept = {**reading, "statements": [{**raw[i], "questions": [int(q[1:]) - 1 for q in c["key_for"]]} for i, c in ids.items()],
            
            "differences": [{"first": d["claims"][0], "second": d["claims"][1]} for d in package["conflicts"] if d["close"] and set(d["claims"]) <= ids.keys()]}
    show: dict[str, list[str]] = {}
    names = {q["id"]: q["text"] for q in package["questions"]}
    for v in package["visuals"]:
        show.setdefault(names[v["question"]], []).append(v["text"])
    return build_outline(package["topic"]["title"], list(names.values()), reading=kept, language=package["language"], show=show)[0]


def talking_points(package: Mapping, outline: Outline) -> list[dict]:
    """Per section: what to cover, the evidence, what only the creator can add. Never a line to speak."""
    language, claims, out = package["language"], {c["id"]: c for c in package["claims"]}, []
    names = {q["text"]: q["id"] for q in package["questions"]}
    for s in outline.sections:
        qid = names.get(s.question)
        if not qid:                                      # opening, own experience, answer, next step: these belong to the creator
            opening = [d for d in package["directions"] if s.purpose == "hook" and d["rule"] in ("conflict", "chapters")]
            out.append({"section": s.id, "purpose": s.purpose, "question": s.question, "cover": opening, "evidence": [],
                        "only_you": [s.creator_input] if s.creator_input else []})
            continue
        disputed = [x for x in s.facts if claims[x]["differs_from"]]
        cover = [suggest.line("cover", language, s.facts)] if s.facts else [suggest.line("cover_none", language, [qid])]
        cover += [suggest.line("cover_both", language, disputed)] if disputed else []
        cover += [d for d in package["directions"] if d["rule"] == "careful" and set(d["based_on"]) & set(s.facts)
                  or d["rule"] == "open" and d["based_on"] == [qid]]
        own = [suggest.TEXT[language]["own_q"]] + [suggest.TEXT[language]["judge_q"]] * bool(disputed)
        out.append({"section": s.id, "purpose": s.purpose, "question": s.question, "cover": cover, "evidence": list(s.facts), "only_you": own})
    return out


def settings(package: Mapping, outline_file: Path) -> tuple[dict, list[str]]:
    """(the settings `production` understands, notes on what was left out and why)."""
    choice, notes = package["choice"], []
    out = {"research_topic": package["topic"]["title"], "research_questions": [q["text"] for q in package["questions"]], "outline": str(outline_file.resolve())}
    try:
        topic_words(out["research_topic"])
    except QueryRejected as exc:
        del out["research_topic"]
        notes.append(f"research_topic is not set: {exc.code}, the title cannot be sent to a public search")
    for name in ("audience", "central_idea"):
        if choice[name]:
            out[name] = choice[name]
    if choice["audience"] or choice["central_idea"]:
        out["judged_by"] = choice["chosen_by"]
    return out, notes


def source_list(package: Mapping) -> str:
    """Plain text for the description of the video: only sources that are quoted, no authors."""
    quoted = {c["source"] for c in package["claims"]}
    return "".join(f"{s['title'] or s['site']}. {s['publisher'] or s['site']}, {s['dated'].removeprefix('published ')}, read {s['retrieved_on']}. {s['url']}\n"
                   for s in package["sources"] if s["id"] in quoted)
