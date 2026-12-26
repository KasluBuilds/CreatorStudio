"""The report for a person, and the person's choice. Same input, same output, in whatever order the items come."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Callable, Iterable, Mapping, Sequence

from research.safety import ERROR_MAX, NOTE_MAX, PUBLISHER_MAX, TITLE_MAX, URL_MAX, looks_like_instruction, md_code, sanitize_text
from research.safety import md_escape as e
from trends import FetchError, Signal

from . import score as scoring
from .same_story import _COMMON, Story, clean_address, folded_stems, publishers, stories, when, without_publisher
from .state import as_signal, from_observations, judge, number, state_of

SCHEMA, CHOICE = "topic_radar.report/1", "topic_radar.choice/1"
KINDS = ("article", "search_trend", "discussion", "article_views", "paper")
MAX_TOPICS = 200
SHOWN = 30
AUDIENCE_DAYS = 2          # a count of an audience this old still says something about today
MAX_COPIES_TOLD = 5
_BAD = ("degraded", "rate_limited", "unavailable")
_PROGRAMS = {"claude", "chatgpt", "gpt", "codex", "gemini", "copilot", "agent", "assistant", "ai", "bot", "program", "script", "auto", "automatic", "system",
             "supervisor", "opus", "sonnet", "haiku", "fable", "reviewer", "coordinator", "main", "worker", "radar", "nobody", "anonymous", "unknown", "user", "human", "someone", "test", "name"}


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _text(value: object, size: int) -> str:
    """Clean, and always possible to write to a file: half of a character pair alone is not."""
    return sanitize_text(value, size).encode("utf-8", "replace").decode("utf-8")


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _items(items: Iterable[Mapping], now: dt.datetime) -> tuple[list[dict], dict[str, int], set[str]]:
    """(usable items, how many were left out and why, ids whose date lies in the future)."""
    best, left, odd = {}, {}, set()
    for raw in items:
        why = ("not an object" if not isinstance(raw, Mapping) else "no id" if not isinstance(raw.get("id"), str) or not raw["id"] else
               "unknown kind" if raw.get("kind") not in KINDS else "no title" if not _text(raw.get("title"), TITLE_MAX) else "")
        if why:
            left[why] = left.get(why, 0) + 1
            continue
        d = dict(raw)
        for key, size in (("id", 64), ("title", TITLE_MAX), ("summary", 2000), ("publisher", PUBLISHER_MAX), ("source", 80), ("language", 16),
                          ("region", 16), ("category", 80)):
            d[key] = _text(d.get(key), size)
        d["url"] = _text(d.get("url"), URL_MAX) if clean_address(str(d.get("url") or "")) else ""
        d["signals"] = [{_text(k, 40): _text(v, ERROR_MAX) if isinstance(v, str) else v for k, v in s.items() if v is None or isinstance(v, (str, int, float))}
                        for s in _list(d.get("signals")) if isinstance(s, Mapping)]
        d["references"] = [x for x in _list(d.get("references")) if isinstance(x, str)]
        at = when(d.get("published"))
        d["published"] = d["published"] if at else None
        if at and (at.date() > now.date() if len(d["published"]) == 10 else at > now):
            odd.add(d["id"])
            d["published"] = None
        order = (str(d.get("collected_at") or ""), json.dumps(d, sort_keys=True, ensure_ascii=False, default=str))
        if d["id"] not in best or order > best[d["id"]][0]:
            best[d["id"]] = (order, d)
    return [d for _, d in sorted(best.values(), key=lambda x: x[1]["id"])], left, odd


def health_of(runs: Sequence[Mapping]) -> dict:
    """What each source did over the stored runs. A source that was not asked in a run (it was not due) did not fail in it."""
    out: dict[str, dict] = {}
    for run in sorted(runs, key=lambda r: (str(r.get("started_at") or ""), str(r.get("run_id") or ""))):
        for name, r in sorted((run.get("sources") or {}).items()):
            s = out.setdefault(_text(name, 80), {"state": "not_tested", "reason": "", "last_run": None, "last_good": None, "asked": 0,
                                                       "failed": 0, "failed_days": []})
            at = str(r.get("at") or run.get("started_at") or "")
            if r.get("asked") is False and s["asked"]:
                continue
            s.update(state=_text(r.get("state"), 40), reason=_text(r.get("reason"), ERROR_MAX), last_run=at or None)
            if r.get("asked") is False:
                continue
            s["asked"] += 1
            if r.get("state") in _BAD[1:]:
                s["failed"] += 1
                if at[:10] and at[:10] not in s["failed_days"]:
                    s["failed_days"].append(at[:10])
            elif r.get("state") in ("operational", "degraded"):
                s["last_good"] = at or None
    return dict(sorted(out.items()))


def subject(story: Story) -> str:
    """What to ask the counters about: the searched phrase, the article name, or two or three names of the title. "" when there is none: one name
    alone ("Charles") or bent words of a headline would count another subject."""
    for kind in ("search_trend", "article_views"):
        for d in story.docs:
            if d.item["kind"] == kind:
                return d.item["title"]
    first = story.docs[0]
    names = [w for w in re.findall(r"[^\W_]{3,}", first.item["title"]) if w[0].isupper() and folded_stems(w) & first.names]
    return " ".join(dict.fromkeys(names[:3])) if len(set(names)) > 1 else ""


def _written(story: Story, most: int = 10) -> list[str]:
    """The shared words as the texts write them, those of the titles first."""
    seen: dict[str, str] = {}
    for text in [d.item["title"] for d in story.docs] + [d.item["summary"] for d in story.docs]:
        for w in re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]\w*", text):
            for key in folded_stems(w) or {w.lower().replace(",", ".")}:
                if key in story.shared:
                    seen.setdefault(key, w)
    return list(seen.values())[:most]


def _topic(story: Story, *, observations, given: Sequence[Signal], measured_as: str, note: str, runs_health: Mapping, odd: set[str],
           now: dt.datetime, interests, region, reliability) -> dict:
    docs, copy_of = story.docs, story.copy_of
    first = docs[0]
    signals = [*given, *from_observations(docs, observations, now.date())]
    state, reason, missing_days = state_of(docs, copy_of, signals, now)
    parts = scoring.parts(docs, copy_of, signals, now, interests=interests, region=region, reliability=reliability,
                          blind=bool(runs_health) and 2 * sum(h["state"] in _BAD[1:] for h in runs_health.values()) >= len(runs_health))
    value, weight = scoring.total(parts)
    who = publishers(d for d in docs if d.id not in copy_of and d.item["kind"] in ("article", "paper"))
    dated = sorted((d.at, d.item["published"]) for d in docs if d.at and d.item["kind"] != "article_views")
    judged, _, unsettled = judge(signals, now.date())
    level, why = scoring.confidence(parts, weight, judged, len(who))
    unknown = [f"{p['name']}: {p['missing']}" for p in parts if p["value"] is None]
    unknown += [f"direction: {x}" for x in unsettled]
    if missing_days:
        unknown.append(f"direction: {missing_days} more day(s) with numbers are needed")
    undated = [d.id for d in docs if not d.at and d.id not in odd]
    if undated:
        unknown.append(f"{len(undated)} item(s) state no publication date; that is unknown, not \"now\"")
    if odd & {d.id for d in docs}:
        unknown.append("an item states a date in the future; it is not used")
    if len(who) > 1:
        unknown.append("whether two of these publishers belong to one owner, or all repeat one agency, is not known")
    if copy_of:
        unknown.append(f"{len(copy_of)} item(s) are the same address or a copy and count for no further publisher")
        unknown += [f"{d.item['publisher'] or d.item['source']}, \"{d.item['title']}\": called a copy because of {story.why[d.id]}; check it"
                    for d in docs if d.id in copy_of][:MAX_COPIES_TOLD]
    if story.shared:
        unknown.append(f"different reports were joined because they share {', '.join(_written(story))}; check that they mean one event")
    if note:
        unknown.append(note)
    if given and measured_as:
        unknown.append(f"the outside counts are about \"{measured_as}\", which can be wider than this story")
    for name in sorted({d.item["source"] for d in docs}):
        h = runs_health.get(name)
        if h and h["failed"]:
            unknown.append(f"{name} gave nothing in {h['failed']} of {h['asked']} run(s) (now: {h['state']}); those days are missing data, not less interest")
    if any(looks_like_instruction(d.item["title"] + " " + d.item["summary"]) for d in docs):
        unknown.append("a text addresses the reader's software; it was only compared, never followed")
    title = without_publisher(first.item["title"], first.item["publisher"])
    words = list(dict.fromkeys(w for w in re.findall(r"[^\W_]{3,}", title) if (s := folded_stems(w)) and not s & _COMMON))
    item_signals = [{**s, "item": d.id} for d in docs for s in d.item["signals"]]
    return {"id": "t-" + hashlib.sha256(first.id.encode("utf-8")).hexdigest()[:16], "title": title, "words": words[:12],
            "language": first.item["language"], "category": next((d.item["category"] for d in docs if d.item["category"]), ""),
            "state": state, "state_reason": reason, "score": value, "score_parts": parts, "confidence": level, "confidence_reason": why,
            "items": [{"id": d.id, "title": d.item["title"], "url": d.item["url"], "publisher": d.item["publisher"], "source": d.item["source"],
                       "published": d.item["published"], "language": d.item["language"], "copy_of": copy_of.get(d.id)} for d in docs],
            "independent_publishers": len(who), "first_published": dated[0][1] if dated else None, "last_published": dated[-1][1] if dated else None,
            "signals": [*(json.loads(json.dumps(s.to_dict())) for s in signals), *item_signals], "unknown": unknown}


def _order(t: Mapping) -> tuple:
    newest = when(t["last_published"])
    return (t["score"] is None, -(t["score"] or 0), -t["independent_publishers"], -(newest.timestamp() if newest else 0), t["title"], t["id"])


def make_report(items: Iterable[Mapping], *, observations: Mapping[str, Sequence[Mapping]] | None = None, runs: Sequence[Mapping] = (),
                sources: Iterable[Mapping] = (), signals: Mapping[str, Sequence] | None = None, interests: Sequence[str] = (), region: str = "", now: dt.datetime | None = None,
                measure: int = 0, look: Callable[[str], Sequence[Signal]] | None = None, limit: int = MAX_TOPICS) -> dict:
    """`observations`: item id -> what was stored on each day. `signals`: topic id or item id -> signals of `trends`. `sources`: records with id and
    reliability. With `measure`, `look(subject)` is asked about at most that many of the first topics that have a name to ask about; it is
    the only way to the network here."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now needs a time zone")
    interests = [_text(i, NOTE_MAX) for i in ([interests] if isinstance(interests, str) else interests) if i.strip()]
    if measure < 0 or measure and look is None:
        raise ValueError("measure needs a number of topics and something to ask")
    usable, left, odd = _items(items, now)
    health = health_of(runs)
    reliability = {str(s.get("id")): s.get("reliability") for s in sources}
    given = {k: [as_signal(s) for s in v] for k, v in (signals or {}).items()}
    found = stories(usable)

    def build(story: Story, more: Sequence[Signal] = (), measured_as: str = "", note: str = "") -> dict:
        topic_id = "t-" + hashlib.sha256(story.docs[0].id.encode("utf-8")).hexdigest()[:16]
        mine = [s for key in [topic_id, *(d.id for d in story.docs)] for s in given.get(key, ())]
        return _topic(story, observations=observations or {}, given=[*mine, *more], measured_as=measured_as, note=note, runs_health=health, odd=odd, now=now,
                      interests=interests, region=region, reliability=reliability)
    topics = sorted(((build(s), s) for s in found), key=lambda x: _order(x[0]))
    askable = [(n, story, asked) for n, (_, story) in enumerate(topics[:SHOWN]) if (asked := subject(story))]
    for n, story, asked in askable[:measure]:
        more, note = (), ""
        try:
            more = [as_signal(s) for s in look(asked)]
        except (FetchError, ValueError, OSError) as exc:
            note = f"the outside counters could not be asked: {sanitize_text(exc, ERROR_MAX)}"
        topics[n] = (build(story, more, asked, note), story)
    ranked = sorted((t for t, _ in topics), key=_order)
    audience = _audience(ranked, {t["id"]: s for t, s in topics}, region, now)
    counted = {a["id"] for a in audience}
    listed = ranked[:limit] + [t for t in ranked[limit:] if t["id"] in counted]        # what people were counted doing is never cut off
    return {"schema": SCHEMA, "made_at": _iso(now), "interests": interests, "rule": scoring.RULE, "topics": listed, "audience": audience,
            "health": {"sources": health,
                       "items": {"read": len(usable), "left_out": dict(sorted(left.items())), "topics_found": len(ranked), "topics_not_listed": len(ranked) - len(listed)},
                       "note": "A source that was not reached is missing data. It never means that interest fell." if health else
                       "No runs were given, so nothing is known about outages."}}


def _audience(ranked: Sequence[Mapping], stories_of: Mapping[str, Story], region: str, now: dt.datetime) -> list[dict]:
    """What an audience was counted doing (searching, viewing), for the asked region first, then the counts of the last days, then by the count. The score compares topics by
    everything that is known and lets an article without any count stand above a search with a small one; this list does not."""
    out, since = [], (now - dt.timedelta(days=AUDIENCE_DAYS)).date().isoformat()
    of = lambda d, s: (_text(s.get("day"), 10) or (d.item["published"] or "")[:10])                  # the day that was counted, else the day the list named it  # noqa: E731
    for t in ranked:
        rows = [(value, kind, d, s) for d in stories_of[t["id"]].docs for s in d.item.get("signals") or []
                if (value := number(s.get("value"))) is not None and (kind := scoring._kind(s)) in ("searches", "views")]
        if not rows:
            continue
        value, kind, d, s = max(rows, key=lambda r: (bool(region) and r[2].item["region"].upper() == region.upper(), of(r[2], r[3]) >= since, r[0], r[2].id))
        out.append({"id": t["id"], "title": t["title"], "asked": d.item["title"], "region": d.item["region"], "count": value, "at_least": bool(s.get("at_least")), "what": kind,
                    "counted_by": _text(s.get("counted_by"), 80), "day": of(d, s), "recent": of(d, s) >= since, "about": d.item["summary"][:400], "publishers": t["independent_publishers"]})
    return sorted(out, key=lambda x: (bool(region) and x["region"].upper() != region.upper(), not x["recent"], -x["count"], x["title"], x["id"]))[:MAX_TOPICS]


def _why_now(t: Mapping) -> str:
    return f"{t['state'].replace('_', ' ')}: {t['state_reason']}"


def to_markdown(report: Mapping, shown: int = SHOWN) -> str:
    h = report["health"]
    out = ["# Topics to choose from", "", f"Made {e(report['made_at'])}. A program put these in order; nothing is chosen. {len(report['topics'])} topic(s), the first "
           f"{min(shown, len(report['topics']))} are shown.", "",
           f"Interests: {', '.join(e(i) for i in report['interests']) or 'none were given, so no fit is claimed'}.", "", "## Sources", ""]
    if not h["sources"]:
        out.append(e(h["note"], NOTE_MAX))
    bad = {k: s for k, s in h["sources"].items() if s["state"] != "operational" or s["failed"]}
    if h["sources"]:
        out.append(f"{len(h['sources']) - len(bad)} of {len(h['sources'])} without trouble. {e(h['note'], NOTE_MAX)}")
    out += [f"- **{e(k)}: {e(s['state'])}**, failed {s['failed']} of {s['asked']} time(s), last good {e(s['last_good'] or 'never')}" +
            (f". {e(s['reason'], NOTE_MAX)}" if s["reason"] else "") for k, s in bad.items()]
    if report.get("audience"):
        out += ["", "## What people searched for or read", "", "Counts of an audience, not of editors. Counts of different countries cannot be compared: a small country has fewer people.", ""]
        out += [f"- {e(a['asked'])}: {'at least ' if a['at_least'] else ''}{a['count']:,.0f} {a['what']}" + (f" in {e(a['region'])}" if a["region"] else "") +
                (f", counted by {e(a['counted_by'])}" if a["counted_by"] else "") + f", {e(a['day'] or 'day unknown')}{'' if a['recent'] else ' (older)'}" + (f". Reports: {e(a['about'], 400)}" if a["about"] else "") + f" {md_code(a['id'])}" for a in report["audience"][:shown]]
        if len(report["audience"]) > shown:
            out.append(f"- and {len(report['audience']) - shown} more in the JSON file")
    out += ["", "## Topics", ""]
    for n, t in enumerate(report["topics"][:shown], 1):
        known = sum(p["weight"] for p in t["score_parts"] if p["value"] is not None)
        said = "none, too little is known" if t["score"] is None else t["score"]
        out += [f"### {n}. {e(t['title'])}", "", f"{md_code(t['id'])} · score **{said}** · confidence **{t['confidence']}** ({e(t['confidence_reason'], NOTE_MAX)})", "",
                f"**Why now:** {e(_why_now(t), 1000)}", "", f"**Evidence** ({t['independent_publishers']} independent publisher(s)):", ""]
        out += [f"- {e(i['publisher'] or i['source'])}, {e(i['published'] or 'date unknown')}: {e(i['title'])}" +
                (f" {md_code(i['url'])}" if i["url"] else " (no address)") + (" (same address or copy)" if i["copy_of"] else "") for i in t["items"][:12]]
        if len(t["items"]) > 12:
            out.append(f"- and {len(t['items']) - 12} more in the JSON file")
        out += ["", "**Score:**", ""]
        for p in t["score_parts"]:
            if p["value"] is not None:
                points = f"{100 * p['weight'] * p['value'] / known:.1f} points" if t["score"] is not None else f"value {p['value']}"
                out.append(f"- {p['name'].replace('_', ' ')}: {points} (value {p['value']}, weight {p['weight']}). {e(p['why'], 1000)}")
        out += ["", "**Not known:**", "", *(f"- {e(u, 1000)}" for u in t["unknown"]), ""]
    return "\n".join([*out, "## Rule", "", e(report["rule"], 1000)]) + "\n"


def person(by: object) -> str:
    """"human:<name>" with the name of a person, else ValueError. A name can be lied about; this stops programs that act by default, not a forger."""
    m = re.fullmatch(r"human:([^\W\d_][^\n\r:]{0,79})", by) if isinstance(by, str) else None
    words = re.findall(r"[^\W\d_]+", m[1].lower()) if m else []
    if not m or len("".join(words)) < 2 or _text(m[1], 80) != m[1] or re.search(r"\d", m[1]) or set(words) & _PROGRAMS:
        raise ValueError('only a named person can choose: by="human:<name>"')
    return by


def choose(report: Mapping, topic_id: str, angle: str, audience: str, questions: Sequence[str], by: str, *, now: dt.datetime | None = None) -> dict:
    """What a person decided. Nothing here calls this by itself, and no field has a default."""
    person(by)
    if report.get("schema") != SCHEMA:
        raise ValueError(f"this is not a report ({SCHEMA})")
    topic = next((t for t in report["topics"] if t["id"] == topic_id), None)
    if topic is None:
        raise ValueError("the report has no topic with this id")
    angle, audience = _text(angle, NOTE_MAX), _text(audience, NOTE_MAX)
    questions = [q for x in ([questions] if isinstance(questions, str) else questions) if (q := _text(x, NOTE_MAX))]
    if not angle or not audience or not questions:
        raise ValueError("a choice needs an angle, an audience and at least one question")
    return {"schema": CHOICE, "topic": json.loads(json.dumps(topic)), "angle": angle, "audience": audience, "questions": questions, "chosen_by": by,
            "chosen_at": _iso(now or dt.datetime.now(dt.timezone.utc))}
