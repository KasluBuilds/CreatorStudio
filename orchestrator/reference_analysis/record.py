"""The record of one reference video, its checks, and the search over all records.

Three kinds of statement are never mixed:
- `measured`: a number a program read from the file (measure.py);
- `observed`: something a named viewer saw at a stated time;
- `interpreted`: a conclusion, always with the statements it rests on.
What nobody looked at is listed under `unknown`. Popularity shows that a video was watched, not that a technique caused it.
"""
from __future__ import annotations

import json
import os
import re
import statistics as st
from pathlib import Path

SECTIONS = ("editing", "audio", "visuals", "creative")
BASES = ("measured", "observed", "interpreted")
LOOK_FOR = {
    "editing": ("cut placement", "transitions", "b-roll", "camera movement", "story structure"),
    "audio": ("background music", "sound effects", "audio transitions", "dialogue and music balance"),
    "visuals": ("captions", "graphics", "visual effects", "composition", "asset placement"),
    "creative": ("hook", "retention", "humour timing", "visual storytelling", "how the edit supports the message"),
}
ASSET_KINDS = ("image", "video", "gif", "sfx", "music", "graphic")
_ID = re.compile(r"ref-[0-9a-f]{12}")


class RecordError(ValueError):
    pass


def finding(section: str, name: str, value, unit: str, note: str) -> dict:
    return {"id": f"{section}.{name}", "section": section, "basis": "measured", "value": value, "unit": unit, "note": note}


def add_measurements(r: dict, m: dict, file: dict | None = None) -> dict:
    """Puts the numbers of measure.measure() into the record as findings."""
    p, look, loud, snd = m["pace"], m["look"], m["loudness"], m["sound"]
    f = [finding("editing", "cuts_per_minute", p["cuts_per_minute"], "per minute", "Visible changes of picture, hard and soft. Cuts between very similar pictures and soft changes between moving pictures are missed."),
         finding("editing", "cuts_per_minute_first_30_s", p["cuts_per_minute_first_30_s"], "per minute", "The same, for the opening only."),
         finding("editing", "cuts_per_minute_by_quarter", p["cuts_per_minute_by_quarter"], "per minute", "First to last quarter of the video."),
         finding("editing", "shot_length", {k: p[k] for k in ("shot_median_s", "shot_p10_s", "shot_p90_s")}, "s", "Median, shortest tenth, longest tenth."),
         finding("editing", "longest_shot", p["longest_shot"], "s", "Where the picture stays longest without a cut."),
         finding("editing", "soft_changes", p["soft_changes"], "count", "One calm picture turns into another without a hard cut (dissolve, fade, slide)."),
         finding("editing", "punch_changes", {"in": p["punch_in"], "out": p["punch_out"]}, "count", "The same picture jumps to a closer or wider frame. A small shift of the camera can be missed."),
         finding("editing", "slow_zooms", {"count": len(m["zooms"]), "examples": m["zooms"][:12]}, "count", "The picture grows or shrinks evenly for at least 3 s."),
         finding("editing", "still_share", m["still_share"], "share", "Part of the video where the picture hardly changes within 2 s."),
         finding("visuals", "colour", look, "0 to 1", "Average of one small picture every 2 s. Warmth is red minus blue.")]
    if loud:
        f.append(finding("audio", "loudness", loud, "LUFS / LU / dBFS", "Loudness of the whole programme (EBU R128)."))
    if snd:
        f += [finding("audio", "pauses", {k: snd[k] for k in ("pauses_per_minute", "pause_median_s", "quiet_share")}, "per minute / s / share", "At least 0.3 s that is 25 dB below the loud parts."),
              finding("audio", "floor", snd["quietest_5_percent_below_loud_db"], "dB below loud", "How far the quietest 5 percent are below the loud parts."),
              finding("audio", "sudden_rises_at_cuts", {k: snd[k] for k in ("cuts_with_sudden_rise", "expected_by_chance", "sudden_rises_per_minute")}, "share",
                      "Cuts with a sudden rise of sound within 0.1 s, against what chance alone would give. Speech also rises suddenly.")]
    r["findings"] = f
    r["duration_s"] = m["file"]["duration_s"]
    r["measured"] = {**m["file"], **({k: file[k] for k in ("sha256", "bytes", "height", "from")} if file else {}), "cut_list": m["cut_list"]}
    return r


def observe(r: dict, *, section: str, topic: str, at_s, text: str, by: str, principle: str = "") -> dict:
    """What a named viewer saw at stated times. `topic` is one of LOOK_FOR. `principle`: the general rule it suggests, if any."""
    if section not in SECTIONS or topic not in LOOK_FOR[section]:
        raise RecordError(f"topic must be one of {', '.join(LOOK_FOR.get(section, SECTIONS))}")
    times = [float(t) for t in at_s]
    if not times or any(not 0 <= t < float("inf") or (r["duration_s"] and t > r["duration_s"] + 1) for t in times):
        raise RecordError("an observation needs at least one time inside the video")
    if not text.strip() or not by.strip():
        raise RecordError("an observation needs a text and a viewer")
    r["observations"].append({"id": f"seen.{len(r['observations']) + 1}", "section": section, "topic": topic, "basis": "observed", "at_s": times, "note": " ".join(text.split())[:600], "by": by.strip()[:80],
                              **({"principle": " ".join(principle.split())[:300]} if principle.strip() else {})})
    return r


def identify_asset(r: dict, *, kind: str, what: str, at_s: float, words: list[str], known_as: str | None = None, known_basis: str | None = None, by: str) -> dict:
    """Something the reference uses that an own video could use too. It is a wish for a search, never a permission to take it from here."""
    if kind not in ASSET_KINDS:
        raise RecordError(f"kind must be one of {', '.join(ASSET_KINDS)}")
    if not what.strip() or not words or not by.strip():
        raise RecordError("an asset needs a description, words to search for and a viewer")
    if not 0 <= float(at_s) < float("inf") or (r["duration_s"] and at_s > r["duration_s"] + 1):
        raise RecordError("the time is not inside the video")
    if known_as and not known_basis:
        raise RecordError("say how the exact work is known")
    r["identified_assets"].append({"id": f"asset-{len(r['identified_assets']) + 1}", "kind": kind, "what": " ".join(what.split())[:300], "at_s": float(at_s), "words": [w.strip()[:60] for w in words if w.strip()],
                                   "known_as": known_as, "known_basis": known_basis, "by": by.strip()[:80], "reusable_from_reference": False})
    return r


def renew(old: dict, new: dict) -> dict:
    """A reference that is read again: the new facts, and everything that people or an earlier measurement added. Nothing is lost."""
    r = {**new, "observations": old["observations"] + new["observations"], "identified_assets": old["identified_assets"] + new["identified_assets"], "topic": {**old["topic"], **new["topic"]}}
    r["popularity"] = old["popularity"] + [p for p in new["popularity"] if p not in old["popularity"]]      # each with its date
    if old["measured"] and not new["measured"]:
        r.update({k: old[k] for k in ("measured", "findings", "licence", "duration_s")})
        r["limits"] = [*new["limits"], f"The measurements are from {old['retrieved'][:10]}, under the licence stated then."]
    return r


def unknown(r: dict) -> list[str]:
    seen = {(o["section"], o["topic"]) for o in r["observations"]}
    out = [f"{s}: {t}" for s, topics in LOOK_FOR.items() for t in topics if (s, t) not in seen]
    return out if r["measured"] else ["everything about the edit: the file was not measured", *out]


def _from_numbers(r: dict, v: dict, say) -> None:
    rate, first, shot = v["editing.cuts_per_minute"], v["editing.cuts_per_minute_first_30_s"], v["editing.shot_length"]
    if rate >= 1:
        say(["pacing", "cuts"], f"Change the picture about every {shot['shot_median_s']:g} s; keep most shots between {shot['shot_p10_s']:g} and {shot['shot_p90_s']:g} s.",
            f"{rate:g} cuts per minute over the whole video.", "editing.cuts_per_minute", "editing.shot_length")
    if rate >= 1 and first >= 1.4 * rate:
        say(["hook", "pacing"], "Open faster than the rest: more changes of picture in the first 30 s, then settle.", f"{first:g} cuts per minute in the opening, {rate:g} overall.", "editing.cuts_per_minute_first_30_s")
    elif rate >= 4 and first <= 0.6 * rate:
        say(["hook", "pacing"], "Open calmly and speed up later: let the first statement or picture stand before cutting quickly.", f"{first:g} cuts per minute in the opening, {rate:g} overall.", "editing.cuts_per_minute_first_30_s")
    quarters = v["editing.cuts_per_minute_by_quarter"]
    if min(quarters) >= 1 and max(quarters) >= 1.8 * min(quarters):
        say(["pacing", "structure"], "Vary the pace between parts instead of keeping one speed.", f"Cuts per minute by quarter: {', '.join(f'{q:g}' for q in quarters)}.", "editing.cuts_per_minute_by_quarter")
    punch = v["editing.punch_changes"]
    if punch["in"] + punch["out"] >= 3:
        say(["zoom", "talking-head"], "Change the frame size of the same shot at a cut (closer, then wider) to hide a jump or stress a sentence.", f"{punch['in']} closer and {punch['out']} wider changes found.", "editing.punch_changes")
    if v["editing.soft_changes"] >= 3:
        say(["transitions"], "Use a soft change where the kind of picture changes (person to screen, part to part) and hard cuts elsewhere.", f"{v['editing.soft_changes']} soft changes among {len(r['measured']['cut_list'])}.", "editing.soft_changes")
    if v["editing.slow_zooms"]["count"] >= 2:
        say(["zoom", "camera"], "Let still or slow pictures move a little: an even, slow zoom over several seconds.", f"{v['editing.slow_zooms']['count']} slow zooms found.", "editing.slow_zooms")
    pauses, floor = v.get("audio.pauses"), v.get("audio.floor")
    if pauses and pauses["quiet_share"] <= 0.04:
        say(["audio", "pacing"], "Leave hardly any silence: cut dead air or carry a quiet sound through it.", f"Only {pauses['quiet_share']:.0%} of the time is quiet.", "audio.pauses")
    elif pauses and pauses["pauses_per_minute"] >= 6:
        say(["audio", "dialogue"], f"Keep short breathing pauses (about {pauses['pause_median_s']:g} s) instead of cutting every gap.", f"{pauses['pauses_per_minute']:g} pauses per minute.", "audio.pauses")
    if floor is not None and floor <= 22:
        say(["audio", "music", "ambience"], f"Keep a bed of sound under everything; here the quietest moments stay {floor:g} dB below the loud ones.", "The sound never falls far. Whether it is music or room sound was not recognised.", "audio.floor")
    hits = v.get("audio.sudden_rises_at_cuts")
    if hits and hits["cuts_with_sudden_rise"] is not None and len(r["measured"]["cut_list"]) >= 15 and hits["cuts_with_sudden_rise"] >= 2 * hits["expected_by_chance"] + 0.05:
        say(["audio", "cuts", "sfx"], "Place cuts on a beat, a hit or the start of a word.", f"{hits['cuts_with_sudden_rise']:.0%} of cuts have a sudden rise of sound; chance would give {hits['expected_by_chance']:.0%}.", "audio.sudden_rises_at_cuts")
    loud = v.get("audio.loudness")
    if loud and loud["integrated_lufs"] is not None:
        say(["audio", "mix"], f"Mix the programme to about {loud['integrated_lufs']:g} LUFS with a loudness range near {loud['range_lu']:g} LU.", "Loudness of the published file.", "audio.loudness")


def principles_of(r: dict) -> list[dict]:
    """General rules of craft that the numbers suggest. No name, wording, melody or picture of the reference goes into them.
    A video that may not be measured gives only what a named viewer concluded."""
    v = {f["id"]: f["value"] for f in r["findings"]}
    out = []

    def say(tags, text, why, *support):
        out.append({"id": f"{r['id']}.p{len(out) + 1}", "reference": r["id"], "basis": "interpreted", "tags": tags, "text": text, "because": why, "rests_on": list(support)})

    if "editing.cuts_per_minute" in v:
        _from_numbers(r, v, say)
    for o in r["observations"]:
        if o.get("principle"):
            say([o["topic"], o["section"]], o["principle"], f"Seen by {o['by']} at {', '.join(f'{t:g} s' for t in o['at_s'][:5])}.", o["id"])
    return out


def check(r) -> list[str]:
    """What is wrong with a record, also with one that somebody edited by hand into another shape."""
    try:
        problems = _check(r)
        if not problems:
            guide([r]), unknown(r), principles_of(r)    # what every reader of a record does with it
            if any(not isinstance(x, str) for p in r.get("principles") or [] for x in [p["id"], p["text"], p["because"], *p["tags"]]):
                raise TypeError("a principle")
        return problems
    except (KeyError, TypeError, AttributeError, ValueError, IndexError) as e:
        return [f"the record has another shape than expected ({type(e).__name__})"]


def _check(r) -> list[str]:
    """Everything wrong with a record; an empty list means it may be stored."""
    if not isinstance(r, dict) or r.get("schema") != "reference/1" or not _ID.fullmatch(str(r.get("id"))):
        return ["not a reference record"]
    bad = []
    if not str(r.get("url", "")).startswith("https://") or not r.get("retrieved"):
        bad.append("address or date of retrieval is missing")
    for p in r.get("popularity", []):
        if not all(p.get(k) for k in ("metric", "stated_by", "url", "retrieved", "meaning")) or not isinstance(p.get("value"), int):
            bad.append("a popularity number without its source or meaning")
    if r.get("measured") and not (r.get("licence") or {}).get("id"):
        bad.append("measured without a licence that allows a copy")
    if r.get("findings") and not r.get("measured"):
        bad.append("numbers without a measured file")
    if any(f.get("basis") != "measured" for f in r.get("findings", [])) or any(o.get("basis") != "observed" or not o.get("by") or not o.get("at_s") for o in r.get("observations", [])):
        bad.append("a statement of the wrong kind")
    if any(a.get("reusable_from_reference") is not False or a.get("kind") not in ASSET_KINDS for a in r.get("identified_assets", [])):
        bad.append("an identified asset may never be taken from the reference")
    if "trending" in json.dumps([r.get("topic", {}), [o.get("note", "") for o in r.get("observations", [])]]).lower() and not any("chart" in p["metric"] for p in r.get("popularity", [])):
        bad.append("called trending without a chart that says so")
    return bad


class Store:
    """One JSON file per reference. Local data: it stays on this computer."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    def add(self, r: dict) -> dict:
        """Save a reference that was just read from its source; an earlier record of it is renewed, not replaced."""
        if (self.folder / f"{r['id']}.json").exists():
            r = renew(self.load(r["id"]), r)
        self.save(r)
        return r

    def save(self, r: dict) -> Path:
        if problems := check(r):
            raise RecordError("; ".join(problems))
        r = {**r, "principles": principles_of(r), "unknown": unknown(r)}
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{r['id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def load(self, ref: str) -> dict:
        if not _ID.fullmatch(ref):
            raise RecordError("not the id of a reference")
        try:
            r = json.loads((self.folder / f"{ref}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RecordError(f"{ref} cannot be read: {type(e).__name__}") from None
        if problems := check(r):
            raise RecordError(f"{ref}: " + "; ".join(problems))
        return r

    def all(self) -> tuple[list[dict], list[str]]:
        """(records, files that cannot be used)"""
        good, bad = [], []
        for p in sorted(self.folder.glob("ref-*.json")):
            try:
                good.append(self.load(p.stem))
            except RecordError as e:
                bad.append(str(e))
        return good, bad


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


def guide(records: list[dict], *, tags=(), words: str = "", limit: int = 12) -> dict:
    """What a planning step asks for: principles for these tags, most supported first, each with the references it comes from,
    and the measured range over all references. Every line stays an interpretation."""
    want, asked = {t.lower() for t in tags}, _words(words)
    groups: dict[tuple, dict] = {}
    for r in records:
        about = _words(" ".join([r["title"], *map(str, r["topic"].values())]))
        for p in r.get("principles") or principles_of(r):
            if want and not want & set(p["tags"]):
                continue
            g = groups.setdefault((tuple(p["tags"]), re.sub(r"-?[\d.]+", "#", p["text"])), {"tags": p["tags"], "basis": "interpreted", "examples": [], "references": [], "match": 0})
            g["examples"].append({"text": p["text"], "because": p["because"], "reference": r["id"], "url": r["url"], "rests_on": p["rests_on"], "match": len(asked & about)})
            g["references"].append(r["id"])
            g["match"] = max(g["match"], len(asked & about))
    ranked = sorted(groups.values(), key=lambda g: (-g["match"], -len(set(g["references"])), g["tags"]))[:limit]
    pace = {r["id"]: next((f["value"] for f in r["findings"] if f["id"] == "editing.cuts_per_minute"), None) for r in records}
    for g in ranked:                                                      # the reference closest to the question speaks first, then the one of middle pace, not an extreme
        known = [p for e in g["examples"] if (p := pace[e["reference"]]) is not None]
        middle = st.median(known) if known else 0
        g["examples"].sort(key=lambda e: (-e["match"], abs(pace[e["reference"]] - middle) if pace[e["reference"]] is not None else float("inf"), e["reference"]))
    ranges = {}
    for key, pick in (("cuts_per_minute", lambda v: v.get("editing.cuts_per_minute")), ("shot_median_s", lambda v: (v.get("editing.shot_length") or {}).get("shot_median_s")),
                      ("integrated_lufs", lambda v: (v.get("audio.loudness") or {}).get("integrated_lufs"))):
        vals = [x for r in records if (x := pick({f["id"]: f["value"] for f in r["findings"]})) is not None]
        if vals:
            ranges[key] = {"from": min(vals), "median": round(st.median(vals), 2), "to": max(vals), "references": len(vals)}
    return {"principles": ranked, "measured_ranges": ranges,
            "caution": "Conclusions from a few references. They show how these videos are made, not that this made them popular. Creator DNA and the creator's own decisions come first."}
