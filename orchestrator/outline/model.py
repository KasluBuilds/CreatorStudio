"""The outline: what a recording should cover, with the source of every fact. It never holds words for the creator to say."""
from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

SCHEMA = "outline/1"
NOTICE = "Questions, facts with sources and things to show. Say it in your own words: nothing here is a line to read out."
PURPOSES = ("hook", "context", "explain", "show", "compare", "own_experience", "payoff", "next_step")
STANDING = ("checked", "unchecked", "disputed", "careful")
MAX_TEXT = 600
PERSON = re.compile(r"human:\s*[^\W\d_][^:]*")      # "human:<name>"; a model or an empty name is nobody


class OutlineError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass(frozen=True)
class Fact:
    """A quote from a source. `standing`: checked (a named person judged it), unchecked, careful (the source itself says "may"),
    disputed (sources differ). Only a checked fact may be stated plainly in the video."""
    id: str
    quote: str
    url: str
    standing: str = "unchecked"
    checked_by: str = ""                  # "human:<name>"
    differs_from: tuple[str, ...] = ()


@dataclass(frozen=True)
class Section:
    id: str
    purpose: str                          # one of PURPOSES
    question: str                         # the viewer's question this part answers
    creator_input: str = ""               # what only the creator can add: an experience, an opinion, a result
    show: tuple[str, ...] = ()            # what to film or demonstrate
    facts: tuple[str, ...] = ()           # Fact ids
    minutes: float | None = None


@dataclass(frozen=True)
class Outline:
    topic: str
    promise: str                          # what the viewer gets, in the creator's own statement or as a question
    sections: tuple[Section, ...]
    facts: tuple[Fact, ...] = ()
    open_questions: tuple[str, ...] = ()  # nobody could answer them yet
    language: str = "hr"
    written_by: str = ""                  # "human:<name>" | "model:<name>" | "program:outline"
    notice: str = NOTICE
    schema: str = SCHEMA

    def to_dict(self) -> dict:
        return json.loads(json.dumps(dataclasses.asdict(self)))

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Outline":
        try:
            if d["schema"] != SCHEMA:
                raise OutlineError([f"schema must be {SCHEMA!r}"])
            data = {k: v for k, v in d.items() if k not in ("sections", "facts", "notice")}
            facts = tuple(Fact(**{**f, "differs_from": tuple(f.get("differs_from", ()))}) for f in d.get("facts", ()))
            sections = tuple(Section(**{**s, "show": tuple(s.get("show", ())), "facts": tuple(s.get("facts", ()))}) for s in d["sections"])
            out = cls(**{**data, "open_questions": tuple(d.get("open_questions", ()))}, sections=sections, facts=facts)
        except (KeyError, TypeError, AttributeError) as exc:
            raise OutlineError([f"not an outline: {type(exc).__name__} {exc}"]) from exc
        return out


@dataclass(frozen=True)
class Finding:
    level: str                            # "error" = do not use it; "advice" = look at it
    code: str
    where: str
    message: str


# a line meant to be read out: speech marks, a stage direction for a voice, or an address to the audience in the first person
_SPOKEN = re.compile(r"^\s*[\"“„»].{15,}[\"”“«]\s*$|\b(?:say|recite|read out|voice-?over|narrator|reci|izgovori|pročitaj)\s*:", re.I)
_GREETING = re.compile(r"^\s*(?:hi|hey|hello|welcome|bok|pozdrav|dobrodošli)\b.{0,60}\b(?:guys|everyone|everybody|friends|back|channel|svima|ljudi|ekip[ao]|kanal\w*|prijatelji)\b", re.I)


_ANNOUNCES = re.compile(r"""^\s*(?:so\W+|ok\W+)?(?:(?:today|in\ this\ video)\b.{0,10}\b(?:i|we)\b|let['’]s\ (?:get\ started|begin|start|go)\b|(?:danas|u\ ovom\ videu)\b.{0,10}\b(?:ću|ćemo)\b)
    |\b(?:i['’]m\ going\ to|i['’]ll|i\ will|we['’]ll|we\ will)\ (?:show|tell|explain|see|look)\b|\b(?:ću|ćemo)\ (?:vam|ti)\b""", re.I | re.X)


def reads_like_a_line(text: str) -> bool:
    """A heuristic for text that puts words in the creator's mouth. It can miss a line that looks like a note."""
    return bool(_SPOKEN.search(text) or _GREETING.search(text) or not text.rstrip().endswith("?") and _ANNOUNCES.search(text))


def check(o: Outline) -> list[Finding]:
    out: list[Finding] = []

    def add(level, code, where, message):
        out.append(Finding(level, code, where, message))
    texts = [("topic", o.topic), ("promise", o.promise)] + [(f"open_questions[{i}]", q) for i, q in enumerate(o.open_questions)]
    for s in o.sections:
        texts += [(f"{s.id}.question", s.question), (f"{s.id}.creator_input", s.creator_input)] + [(f"{s.id}.show", x) for x in s.show]
    for where, t in texts:
        if not isinstance(t, str) or len(t) > MAX_TEXT:
            add("error", "TEXT_INVALID", where, f"needs text of at most {MAX_TEXT} characters")
        elif reads_like_a_line(t):
            add("error", "WRITES_DIALOGUE", where, "reads like a line for the creator to say; state the question or the point instead")
    for name, items in (("section", o.sections), ("fact", o.facts)):
        ids = [x.id for x in items]
        for x in sorted({i for i in ids if ids.count(i) > 1 or not isinstance(i, str) or not i}, key=str):
            add("error", "ID_INVALID", str(x), f"{name} ids must be there and be unique")
    if not o.topic or not o.sections:
        add("error", "EMPTY", "outline", "an outline needs a topic and sections")
        return out
    facts = {f.id: f for f in o.facts}
    for f in o.facts:
        if f.standing not in STANDING or not f.quote or not str(f.url).startswith("https://"):
            add("error", "FACT_WITHOUT_SOURCE", f.id, "a fact needs its quote, an https address and a known standing")
        if f.standing == "checked" and not PERSON.fullmatch(str(f.checked_by)):
            add("error", "CHECKED_BY_NOBODY", f.id, "only a named person can mark a fact as checked")
        if f.standing == "checked" and f.differs_from:
            add("advice", "CHECKED_BUT_DISPUTED", f.id, "other sources give something else; say so in the video")
    used: dict[str, int] = {}
    for s in o.sections:
        if s.purpose not in PURPOSES:
            add("error", "PURPOSE_UNKNOWN", s.id, f"purpose must be one of {', '.join(PURPOSES)}")
        if not s.question:
            add("error", "SECTION_WITHOUT_QUESTION", s.id, "say which question of the viewer this part answers, or drop it")
        for x in s.facts:
            used[x] = used.get(x, 0) + 1
            if x not in facts:
                add("error", "FACT_UNKNOWN", s.id, f"names fact {x!r}, which is not in the outline")
            elif facts[x].standing != "checked":
                add("advice", "FACT_NOT_CHECKED", s.id, f"{x} is {facts[x].standing}: check it, or say in the video that it is not certain")
        if not (s.facts or s.show or s.creator_input):
            add("advice", "SECTION_EMPTY", s.id, "nothing to say or show yet: add an experience, a demonstration or a fact")
        if s.minutes is not None and (isinstance(s.minutes, bool) or not isinstance(s.minutes, (int, float)) or not 0 < s.minutes <= 120):
            add("error", "MINUTES_INVALID", s.id, "minutes must be between 0 and 120")
    purposes = [s.purpose for s in o.sections]
    if purposes[0] != "hook":
        add("advice", "NO_HOOK", o.sections[0].id, "the first section should raise the question that keeps people watching")
    if "payoff" not in purposes:
        add("advice", "NO_PAYOFF", "outline", "no section answers the opening question")
    elif "hook" in purposes and purposes.index("payoff") < purposes.index("hook"):
        add("error", "PAYOFF_BEFORE_HOOK", "outline", "the answer comes before the question")
    if purposes.count("hook") > 1:
        add("advice", "TWO_HOOKS", "outline", "one opening question is enough")
    if "show" not in purposes and not any(s.show for s in o.sections):
        add("advice", "NOTHING_TO_SEE", "outline", "nothing is shown; a video needs pictures of its own")
    if "own_experience" not in purposes and not any(s.creator_input for s in o.sections):
        add("advice", "NOTHING_OF_THE_CREATOR", "outline", "nothing here needs you; what did you see, try or think yourself?")
    if not o.promise:
        add("advice", "NO_PROMISE", "outline", "say what the viewer gets")
    for x in sorted(set(facts) - set(used)):
        add("advice", "FACT_UNUSED", x, "no section uses this fact")
    return out
