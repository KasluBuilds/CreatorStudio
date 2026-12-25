"""The choice: which topic, from which angle, for whom, with which questions. Only a person makes one."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Mapping

from outline.model import PERSON, reads_like_a_line
from research.safety import sanitize_text

SCHEMA = "topic_radar.choice/1"
MAX_QUESTIONS, MAX_TEXT = 12, 300
_HR = re.compile(r"[čćžšđ]|\b(?:koji|koja|koje|kako|koliko|gdje|kada|zbog|mogu|treba|je li|da li)\b", re.I)


class ChoiceError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def load_choice(path: str | Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ChoiceError("CHOICE_UNREADABLE", str(exc)) from exc


def read_choice(choice: Any) -> dict:
    """A cleaned copy, or ChoiceError. Text is cleaned like all text from outside; nothing is added."""
    if not isinstance(choice, Mapping) or choice.get("schema") != SCHEMA:
        raise ChoiceError("CHOICE_INVALID", f"needs a JSON object with the schema {SCHEMA}")
    by = choice.get("chosen_by")
    if not isinstance(by, str) or not PERSON.fullmatch(by):
        raise ChoiceError("CHOOSER_NOT_A_PERSON", "chosen_by must name a person, written human:<name>; a program does not choose what the creator talks about")
    topic = choice.get("topic")
    if not isinstance(topic, Mapping) or not isinstance(topic.get("title"), str) or not topic["title"].strip():
        raise ChoiceError("CHOICE_INVALID", "the choice needs a topic with a title")
    for name in ("items", "words", "score_parts", "signals", "unknown"):
        if not isinstance(topic.get(name) or [], list):
            raise ChoiceError("CHOICE_INVALID", f"topic.{name} must be a list")
    questions = choice.get("questions")
    if not isinstance(questions, list) or not 1 <= len(questions) <= MAX_QUESTIONS:
        raise ChoiceError("NO_QUESTIONS", f"write 1 to {MAX_QUESTIONS} questions the video should answer; the program does not invent them")
    out = {"schema": SCHEMA, "chosen_by": by.strip()}
    for name, value in [("angle", choice.get("angle")), ("audience", choice.get("audience")), ("central_idea", choice.get("central_idea")),
                        ("chosen_at", choice.get("chosen_at")), *((f"questions[{i}]", q) for i, q in enumerate(questions))]:
        if not isinstance(value, (str, type(None))) or len(value or "") > MAX_TEXT:
            raise ChoiceError("CHOICE_INVALID", f"{name} must be text of at most {MAX_TEXT} characters")
        if name.startswith("questions") and not (value or "").strip():
            raise ChoiceError("CHOICE_INVALID", f"{name} is empty")
        if reads_like_a_line(value or ""):
            raise ChoiceError("WRITES_DIALOGUE", f"{name} reads like a line to speak; state the question or the point instead")
        out[name] = sanitize_text(value or "", MAX_TEXT)
    out["questions"] = list(dict.fromkeys(out.pop(f"questions[{i}]") for i in range(len(questions))))
    title = sanitize_text(topic["title"], MAX_TEXT).strip(" \"“”„«»")
    if not title or reads_like_a_line(title):
        title = sanitize_text(" ".join(map(str, topic.get("words") or [])), MAX_TEXT)
        if not title or reads_like_a_line(title):
            raise ChoiceError("CHOICE_INVALID", "the title of the topic cannot be used as the name of a topic")
    out["topic"] = {**topic, "title": title, "items": [x for x in topic.get("items") or [] if isinstance(x, Mapping)]}
    return out


def language_of(choice: Mapping) -> str:
    """"hr" or "en": the language of the person's questions, for the wording of the suggestions."""
    return "hr" if _HR.search(" ".join(choice["questions"])) else "en"


def day(value: Any) -> dt.date | None:
    """The day of an ISO date or time; None when it is not stated in full."""
    try:
        return dt.date.fromisoformat(value[:10]) if isinstance(value, str) else None
    except ValueError:
        return None
