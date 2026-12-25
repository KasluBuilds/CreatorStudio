"""The topic opportunity brief: what was measured, and apart from it a suggestion that says it is one."""
from __future__ import annotations

import datetime as dt
from typing import Iterable, Mapping, Sequence

from research.safety import NOTE_MAX, md_escape as e, sanitize_text
from source_reading.statements import stems

from .signals import FALLING, RISING, RULE, STEADY, TOO_LITTLE, UNAVAILABLE, Signal

SCHEMA = "trends.brief/1"
NOTE = ("Numbers counted by others, each with its own meaning; they are not added up, and none of them is the popularity of a video topic. "
        "Seasons, news events and holidays are not taken into account. The creator decides.")
_SAYS = {RISING: "rising", STEADY: "steady", FALLING: "falling", TOO_LITTLE: "too few numbers to say", UNAVAILABLE: "not available"}


def fit(texts: Iterable[str], interests: Sequence[str]) -> list[dict]:
    """Interests that share a word with one of the texts. Words only: nothing here knows what they mean."""
    words = {stem: word for text in texts for word in text.split() for stem in stems(word)}
    out = []
    for interest in interests:
        shared = sorted({words[s].strip(".,;:!?()\"'") for s in stems(interest) if s in words})
        if shared:
            out.append({"interest": sanitize_text(interest, NOTE_MAX), "shared_words": shared})
    return out


def build_brief(topic: str, signals: Sequence[Signal], *, interests: Sequence[str] = (), today: dt.date | None = None) -> dict:
    """`interests`: what the creator has named as interests, in their words. Without any, no fit is claimed."""
    interests = [i for i in ([interests] if isinstance(interests, str) else interests) if i.strip()]
    found = fit([topic, *(s.subject for s in signals if s.state != UNAVAILABLE)], interests)
    known = [s for s in signals if s.state in (RISING, STEADY, FALLING)]
    reasons = [f"shares the word(s) {', '.join(x['shared_words'])} with the interest \"{x['interest']}\"" for x in found]
    reasons += [f"{s.source}: {_SAYS[s.state]}{_percent(s)}" + (f"; {s.reason}" if s.reason else "") for s in known] if found else []
    if not interests:
        text = "No interests were given, so nothing is said about whether the topic fits."
    elif not found:
        text = "The topic shares no word with the interests that were given. It may still fit in a way that words do not show."
    else:
        text = "The topic could fit. " + ("Attention is rising in at least one place." if any(s.state == RISING for s in known) else
                                          "No measured signal is rising; that is no reason against it." if known else "How much attention it gets could not be measured.")
    return {"schema": SCHEMA, "topic": sanitize_text(topic, NOTE_MAX), "made_on": str(today or dt.datetime.now(dt.timezone.utc).date()), "note": NOTE, "rule": RULE,
            "measured": [s.to_dict() for s in signals],
            "suggestion": {"label": "SUGGESTION by a program, not a measurement", "text": text, "fits": found, "reasons": reasons}}


def _percent(s: Signal) -> str:
    return f" ({s.change:+.0%})" if s.change is not None else ""


def to_markdown(brief: Mapping) -> str:
    out = [f"# {e(brief['topic'])}", "", f"> {brief['note']}", "", "## Measured", ""]
    for d in brief["measured"]:
        s = Signal(**d)
        out.append(f"- **{e(s.source)}, {e(s.subject)}: {_SAYS[s.state]}**{_percent(s)}" + (f". {e(s.reason, NOTE_MAX)}" if s.reason else ""))
        if s.recent_total is not None:
            out.append(f"  - {s.recent_total} from {s.recent_from} to {s.recent_to}; {s.before_total} from {s.before_from} to {s.before_to}")
        out.append(f"  - counted: {e(s.counted, NOTE_MAX)}. By: {e(s.counted_by)}" + (f", fetched {s.fetched_on}" if s.fetched_on else ""))
    out += ["", f"Rule: {brief['rule']}.", "", f"## {e(brief['suggestion']['label'])}", "", e(brief["suggestion"]["text"], NOTE_MAX), ""]
    return "\n".join([*out, *(f"- {e(r, NOTE_MAX)}" for r in brief["suggestion"]["reasons"])]).rstrip() + "\n"
