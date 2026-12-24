"""A first outline from the creator's idea and what source_reading found. A frame to change, not a finished plan."""
from __future__ import annotations

import re
from typing import Mapping, Sequence

from source_reading.statements import stems

from .model import PERSON, Fact, Finding, Outline, OutlineError, Section, check

PER_SECTION = 4                         # facts no person has checked and no source disputes; the others are all kept

TEXT = {
    "en": dict(hook="What would surprise a viewer about this: {topic}?", own="What have you tried or seen yourself?", payoff="So what is the answer to the opening question?",
               own_input="Your own result, mistake or opinion about {topic}", next="What can the viewer try next?", show="Show it: {q}",
               result="Show the result, also if it failed", say="What does your own experience say about this?"),
    "hr": dict(hook="Što bi gledatelja iznenadilo kod teme: {topic}?", own="Što si sam probao ili vidio?", payoff="Koji je dakle odgovor na početno pitanje?",
               own_input="Vlastiti rezultat, greška ili mišljenje o temi: {topic}", next="Što gledatelj može sam probati?", show="Pokaži: {q}",
               result="Pokaži rezultat, i ako nije uspjelo", say="Što o tome kaže tvoje iskustvo?"),
}
_COMPARE = re.compile(r"\b(?:versus|vs|better|difference|compare|ili|bolj\w+|razlik\w+|uspored\w+)\b", re.I)


def facts_from(reading: Mapping, checked: Mapping[str, str] | None = None) -> list[Fact]:
    """`reading`: `Reading.to_dict()`. `checked`: statement id -> "human:<name>" for quotes a person has judged."""
    checked, differs = dict(checked or {}), {}
    for d in reading.get("differences", ()):
        differs.setdefault(d["first"], []).append(d["second"])
        differs.setdefault(d["second"], []).append(d["first"])
    unknown = sorted(set(checked) - {s["id"] for s in reading["statements"]})
    if unknown:
        raise OutlineError([f"checked names statements that do not exist: {', '.join(unknown)}"])
    nobody = sorted(k for k, by in checked.items() if not PERSON.fullmatch(str(by)))
    if nobody:
        raise OutlineError([f"only a named person can check a fact, written human:<name>: {', '.join(nobody)}"])
    out = []
    for s in reading["statements"]:
        by = checked.get(s["id"], "")
        standing = "checked" if by else "disputed" if s["id"] in differs else "careful" if s.get("careful") else "unchecked"
        out.append(Fact(s["id"], s["quote"], s["url"], standing, by, tuple(sorted(differs.get(s["id"], ())))))
    return out


def _key(question: str) -> str:
    return " ".join(question.casefold().split()).rstrip(" ?!.")


def build_outline(topic: str, questions: Sequence[str], *, reading: Mapping | None = None, checked: Mapping[str, str] | None = None,
                  promise: str = "", language: str = "hr", show: Mapping[str, Sequence[str]] | None = None) -> tuple[Outline, list[Finding]]:
    """One section per question, in the given order, between an opening and an answer. `show`: question -> what to film."""
    words = TEXT.get(language.lower().split("-")[0], TEXT["en"])
    questions = [q.strip() for q in questions if q.strip()]
    facts = facts_from(reading, checked) if reading else []
    asked = (list(reading["questions"]) or [topic]) if reading else []        # a reading without questions is about the topic
    if facts and not questions:
        questions = asked
    by_question: dict[str, list[str]] = {}
    for s in (reading or {}).get("statements", ()):
        for i in s["questions"]:
            if 0 <= i < len(asked):
                by_question.setdefault(_key(asked[i]), []).append(s["id"])
    sections = [Section("s1", "hook", words["hook"].format(topic=topic))]
    order = {"checked": 0, "unchecked": 1, "careful": 2, "disputed": 3}
    standing, differs = {f.id: f.standing for f in facts}, {f.id: f.differs_from for f in facts}
    for q in questions:
        mine = sorted(by_question.get(_key(q), ()), key=lambda x: order[standing[x]])
        plain = [x for x in mine if standing[x] in ("unchecked", "careful")]
        picked = [x for x in mine if x not in plain[PER_SECTION:]]
        for x in picked:                                                          # grows: every side of a dispute comes along
            picked += [y for y in dict.fromkeys(differs[x]) if y not in picked]
        picked = tuple(picked)
        sections.append(Section(f"s{len(sections) + 1}", "compare" if _COMPARE.search(q) else "explain", q, "" if picked else words["say"],
                                tuple((show or {}).get(q, ())) or (words["show"].format(q=q.rstrip("?")),), picked))
    n = len(sections)
    sections += [Section(f"s{n + 1}", "own_experience", words["own"], words["own_input"].format(topic=topic), (words["result"],)),
                 Section(f"s{n + 2}", "payoff", words["payoff"], words["own_input"].format(topic=topic))]
    if n < 8:
        sections.append(Section(f"s{n + 3}", "next_step", words["next"], words["own_input"].format(topic=topic)))
    used = {x for s in sections for x in s.facts}
    o = Outline(topic, promise, tuple(sections), tuple(f for f in facts if f.id in used),
                tuple(q for q in questions if not by_question.get(_key(q))), language, "program:outline")
    left = [f.id for f in facts if f.id not in used]
    more = [Finding("advice", "FACTS_LEFT_OUT", "reading", f"{len(left)} quote(s) of the reading are not in the outline: {', '.join(left[:20])}"
                    + (" ..." if len(left) > 20 else ""))] if left else []
    return o, check(o) + more


def compare_with_transcript(o: Outline, lines: Sequence[Mapping]) -> list[dict]:
    """After filming: which sections the recording seems to cover. `lines`: transcript rows with `text` and `start_s`. A word
    match: it finds the place to look at and does not judge what was said. A question made only of the topic's words cannot be looked for."""
    spoken = [(float(r["start_s"]), stems(str(r["text"]))) for r in lines]
    facts = {f.id: f for f in o.facts}
    out = []
    for s in o.sections:
        wanted = stems(s.question) - (stems(o.topic) if s.purpose in ("explain", "compare", "show") else set())
        best = max(((len(wanted & w), -at) for at, w in spoken), default=(0, 0))
        share = len(wanted & set().union(*(w for _, w in spoken))) / len(wanted) if wanted and spoken else 0.0
        judged = bool(wanted) and s.purpose in ("explain", "compare", "show")
        out.append({"section": s.id, "question": s.question,
                    "state": "look_yourself" if not judged else "covered" if share >= 0.6 and best[0] >= 1 else "partly" if share >= 0.3 else "missing",
                    "first_place_s": -best[1] if judged and best[0] else None,
                    "facts_not_heard": [x for x in s.facts if x in facts and facts[x].standing == "checked" and spoken and
                                        max(len(stems(facts[x].quote) & w) for _, w in spoken) < max(2, len(stems(facts[x].quote)) * 0.3)]})
    return out


def to_markdown(o: Outline, findings: Sequence[Finding] = ()) -> str:
    """For a person to read and change. Text from outside is escaped."""
    from research.safety import md_escape as e
    mark = {"checked": "checked", "unchecked": "NOT CHECKED", "careful": "NOT CHECKED, the source itself is careful", "disputed": "SOURCES DIFFER"}
    facts = {f.id: f for f in o.facts}
    out = [f"# {e(o.topic)}", "", f"> {o.notice}", ""]
    if o.promise:
        out += [f"**What the viewer gets:** {e(o.promise)}", ""]
    for i, s in enumerate(o.sections, 1):
        out += [f"## {i}. {e(s.question)}", "", f"Purpose: {s.purpose.replace('_', ' ')}" + (f", about {s.minutes:g} min" if s.minutes else ""), ""]
        out += [f"- From you: {e(s.creator_input)}"] if s.creator_input else []
        out += [f"- Show: {e(x)}" for x in s.show]
        for x in s.facts:
            f = facts[x]
            out.append(f"- Fact ({mark[f.standing]}): \"{e(f.quote, 1000)}\" ({e(f.url, 2000)})")
        out.append("")
    if o.open_questions:
        out += ["## Still open", ""] + [f"- {e(q)}" for q in o.open_questions] + [""]
    if findings:
        out += ["## Before filming", ""] + [f"- {f.level}: {e(f.message)} ({e(f.where)})" for f in findings] + [""]
    return "\n".join(out)
