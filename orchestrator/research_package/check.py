"""Checks a package against the pages it was made from. Asks no site and judges no truth."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from outline import Outline, OutlineError
from outline import check as check_outline
from outline.model import reads_like_a_line
from source_reading import build_report
from source_reading.reading import load_page, page_problem
from source_reading.statements import Statement, holds

from .assemble import SCHEMA, mended
from .assemble import package as assemble
from .choice import is_person
from .handover import outline_of, talking_points
from .suggest import contents, unsupported

TYPES = ("quotation", "paraphrase", "analysis", "suggestion")
PAGES = Path("research") / "pages"


@dataclass(frozen=True)
class Problem:
    code: str
    where: str
    message: str


def fingerprint(package: Mapping) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in package.items() if k != "sha256"}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def check(package: Any, folder: str | os.PathLike) -> list[Problem]:
    """`folder`: the folder of the package. An empty list means: consistent with the stored pages, not true."""
    if not isinstance(package, Mapping) or package.get("schema") != SCHEMA:
        return [Problem("NOT_A_PACKAGE", "package", f"needs the schema {SCHEMA}")]
    out: list[Problem] = []
    try:
        if package.get("sha256") != fingerprint(package):
            out.append(Problem("PACKAGE_CHANGED", "package", "it is not as the program wrote it: damaged, or changed by hand"))
        _check(package, Path(folder), lambda *a: out.append(Problem(*a)))
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        out.append(Problem("PACKAGE_DAMAGED", "package", f"a part is missing or has the wrong form: {type(exc).__name__} {exc}"))
    return out


def _check(p: Mapping, folder: Path, add) -> None:
    if not is_person(p["choice"]["chosen_by"]):
        add("CHOOSER_NOT_A_PERSON", "choice", "a person chooses the topic")
    sources, claims, pages = {s["id"]: s for s in p["sources"]}, {}, {}
    for s in p["sources"]:
        path = folder / PAGES / Path(s["file"]).name
        pages[s["id"]] = page = load_page(path)
        if page is None:
            add("PAGE_CHANGED", s["id"], page_problem(path))
        elif page["final_url"] != s["url"] or page["text_sha256"] != s["text_sha256"]:
            add("PAGE_CHANGED", s["id"], "the stored page is not the one this package was made from")
        elif s["retrieved_on"] != page["retrieved_on"] or page["published"] and s["published"] != page["published"]:
            add("SOURCE_DIFFERS", s["id"], "its dates are not those of the stored page")
    for c in p["claims"]:
        where = str(c.get("id"))
        if where in claims:
            add("ID_TWICE", where, "two claims have one id")
        claims[where] = c
        if c.get("type") != "quotation":
            add("CLAIM_NOT_QUOTED", where, "a claim is a quotation; anything else is an analysis or a suggestion")
        s = sources.get(c.get("source"))
        if s is None:
            add("CLAIM_WITHOUT_SOURCE", where, "it names no source of this package")
            continue
        page = pages[s["id"]]
        if c["url"] != s["url"] and (page is None or c["url"] not in [x[2] for x in page["parts"]]):
            add("SOURCE_NOT_READ", where, "its address does not belong to a source that was read")
        if any(c[k] != s[k] for k in ("published", "dated", "retrieved_on", "kind")):
            add("SOURCE_DIFFERS", where, "date or kind is not that of its source")
        if page is not None and not (c["text"] and holds(Statement(where, s["url"], c["text"], c["start"], c["end"], s["text_sha256"], ()), page["text"])):
            add("QUOTE_NOT_FOUND", where, "these words are not at this place of the stored page")
    known = {*claims, *(q["id"] for q in p["questions"]), "topic", "angle", "audience"}
    allowed = contents([c["text"] for c in claims.values()] + [q["text"] for q in p["questions"]] + [p["choice"][k] for k in ("angle", "audience", "central_idea")])
    for d in p["conflicts"]:
        if len(set(d["claims"])) != 2 or not set(d["claims"]) <= claims.keys() or [x["quote"] for x in d["sides"]] != [claims[i]["text"] for i in d["claims"]]:
            add("CONFLICT_INCOMPLETE", "conflicts", "a conflict shows both quotes as they are")
    groups = p["source_groups"]
    if any(sources[i]["kind"] != "primary" for i in groups["primary"]):
        add("SOURCE_UPGRADED", "source_groups", "a source stands under primary whose kind is another one")
    lines = [(f"{part}[{i}]", x) for part in ("why_now", "conflicts", "context", "unknowns", "directions", "visuals", "risks") for i, x in enumerate(p[part])]
    lines += [("freshness", p["freshness"])]
    for t in p["talking_points"]:
        lines += [(f"talking_points.{t['section']}", x) for x in t["cover"]]
        if not set(t["evidence"]) <= claims.keys():
            add("CLAIM_WITHOUT_SOURCE", f"talking_points.{t['section']}", "it names evidence that is not a claim of this package")
        for text in t["only_you"]:
            if reads_like_a_line(text):
                add("WRITES_DIALOGUE", f"talking_points.{t['section']}", "reads like a line for the creator to say")
    for where, x in lines:
        if x.get("type") not in TYPES[2:]:
            add("TYPE_MISSING", where, f"a line outside the claims is one of: {', '.join(TYPES[2:])}")
        if x.get("type") == "suggestion":
            if not x["based_on"] or not set(x["based_on"]) <= known:
                add("SUGGESTION_WITHOUT_BASIS", where, "a suggestion names the quotes or questions it comes from")
            wrong = unsupported(x["text"], allowed)
            if wrong:
                add("SUGGESTION_UNSUPPORTED", where, f"no quote and nothing the person wrote contains: {', '.join(wrong)}")
            if reads_like_a_line(x["text"]):
                add("WRITES_DIALOGUE", where, "reads like a line for the creator to say")
    _files(folder, claims, add)
    if all(pages.values()):
        _again(p, folder, add)


def _again(p: Mapping, folder: Path, add) -> None:
    """Makes the package again from the stored files and compares it."""
    try:
        choice, found, reading = (json.loads((folder / name).read_text(encoding="utf-8"))
                                  for name in ("choice.json", "research/search.json", "research/reading.json"))
        now, listed = dt.datetime.fromisoformat(p["made_at"]), {x["url"]: x for x in found["report"]["sources"]}
        reading = mended(reading, listed)
        made = assemble(choice, build_report(reading, folder / PAGES, found=found["report"], today=now.date()), reading, p["language"], now, listed)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        add("FILES_UNREADABLE", "research", f"choice, search or reading cannot be used for the comparison: {type(exc).__name__} {exc}")
        return
    made["talking_points"] = talking_points(made, outline_of(made, reading))
    made = json.loads(json.dumps(made))
    of_source = ("title", "authors", "publisher", "published", "modified", "dated", "kind", "stated_by")
    for part, code, names in (("sources", "SOURCE_DIFFERS", of_source), ("claims", "CONFIDENCE_DIFFERS", ("confidence",))):
        before = {x["id"]: x for x in made[part]}
        for x in p[part]:
            wrong = [n for n in names if x["id"] in before and x[n] != before[x["id"]][n]]
            if wrong:
                add(code, x["id"], f"not what the stored files give: {', '.join(wrong)}")
            elif part == "claims" and x["id"] in before and x != before[x["id"]]:
                add("PART_DIFFERS", x["id"], "not what the stored files give")
    for part in (made.keys() | p.keys()) - {"schema", "made_at", "sources", "claims", "sha256", "settings", "settings_notes"}:
        if part not in made or made[part] != p.get(part):
            add("PART_DIFFERS", part, "not what the stored files give")
    if [x["id"] for x in made["claims"]] != [x["id"] for x in p["claims"]]:
        add("PART_DIFFERS", "claims", "the stored files give other claims, or another order")


def _files(folder: Path, claims: Mapping, add) -> None:
    """The outline may be changed by the creator; it must stay an outline, and its facts must be quotes of this package."""
    try:
        o = Outline.from_dict(json.loads((folder / "outline.json").read_text(encoding="utf-8")))
        for f in check_outline(o):
            if f.level == "error":
                add(f.code, f"outline.{f.where}", f.message)
        for f in o.facts:
            if f.id not in claims or claims[f.id]["text"] != f.quote:
                add("QUOTE_NOT_FOUND", f"outline.{f.id}", "this fact is not a quote of the package")
    except (OSError, ValueError, OutlineError) as exc:
        add("OUTLINE_UNREADABLE", "outline.json", str(exc))
    path = folder / "paraphrases.json"
    if path.exists():
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not all(isinstance(x, Mapping) for x in rows):
            add("PARAPHRASES_DAMAGED", "paraphrases.json", "needs a list of paraphrases")
            return
        for i, x in enumerate(rows):
            if x["type"] != "paraphrase" or not is_person(x["by"]):
                add("PARAPHRASE_BY_NOBODY", f"paraphrases[{i}]", "only a named person writes a paraphrase")
            if x["claim"] not in claims:
                add("CLAIM_WITHOUT_SOURCE", f"paraphrases[{i}]", "it names no claim of this package")
