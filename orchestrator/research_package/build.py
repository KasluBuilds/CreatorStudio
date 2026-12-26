"""Search, read, assemble. What was fetched is stored at once, so a run that stopped continues without asking for it again."""
from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from outline import check as check_outline
from outline import to_markdown as outline_markdown
from research.safety import sanitize_text
from research_providers import Budget, InputRejected, build_packet
from source_reading import Web, build_report, read_sources, save_report
from source_reading import to_packet as reading_packet
from source_reading.kinds import SOCIAL, source_kind
from source_reading.reading import READ, SourceState, load_page
from source_reading.statements import stems
from source_reading.web import site

from .assemble import mended
from .assemble import package as assemble
from .check import PAGES, check, fingerprint
from .choice import MAX_TEXT, is_person, language_of, read_choice
from .handover import outline_of, settings, source_list, talking_points
from .markdown import points_markdown, to_markdown, visuals_markdown

OWN_FIRST = 6                           # addresses the topic brings along that are opened before those of the search
MAX_SOURCES = 12
LONG_TITLE = 6                          # a headline of more words is also searched by the words of the topic


class PackageError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _write(path: Path, content: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _stored(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None                                      # missing or cut off: that step is made again


def build(choice: Mapping, folder: str | os.PathLike, *, transport=None, web: Web | None = None, budget: Budget = Budget(), also: Sequence[str] = (),
          forms: Sequence[str] = (), language: str = "", limit: int = MAX_SOURCES, now: dt.datetime | None = None) -> dict:
    """`transport`: of research_providers, `web`: of source_reading; without them the real network is used, within their budgets.
    `forms`: other wordings to search, such as an English or scientific name. `language` of the suggestions: hr or en."""
    choice, folder, now = read_choice(choice), Path(folder), now or dt.datetime.now(dt.timezone.utc)
    language = language or language_of(choice)
    if language not in ("hr", "en"):
        raise PackageError("LANGUAGE_UNSUPPORTED", "the suggestions are worded in hr or en")
    if (folder / "package.json").exists():
        raise PackageError("ALREADY_FINISHED", f"{folder} holds a finished package, which is not replaced; use a new folder")
    begun = _stored(folder / "choice.json")
    if begun is None and folder.exists() and any(folder.iterdir()):
        raise PackageError("FOLDER_IN_USE", f"{folder} holds other files; use a new folder")
    if begun is not None and begun != json.loads(json.dumps(choice)):
        raise PackageError("OTHER_CHOICE", f"{folder} was begun for another choice; use a new folder")
    _write(folder / "choice.json", choice)
    work = folder / "research"
    found = _stored(work / "search.json")
    if found is not None:
        _formed(found, work / "search.json", lambda d: all(isinstance(x["url"], str) for x in d["report"]["sources"])
                and isinstance(d["report"]["status"], str))
    if found is None or found["report"]["status"] == "failed":
        found = _search(choice, work, transport, budget, also, forms)
    _write(work / "search.json", found)
    listed = {x["url"]: x for x in found["report"]["sources"]}
    reading = _stored(work / "reading.json")
    if reading is not None:
        _formed(reading, work / "reading.json", lambda d: isinstance(d["statements"], list) and all(isinstance(s["state"], str) for s in d["sources"]))
        if any(load_page(folder / PAGES / Path(s["file"]).name) is None for s in reading["sources"] if s["state"] == READ):
            reading = None                               # a page is damaged or gone: it is read again
    if reading is None:
        got = read_sources(_to_open(choice["topic"], found["report"], choice["questions"]), choice["questions"],
                           folder / PAGES, topic=choice["topic"]["title"], web=web, limit=limit, today=now.date())
        reading = mended(got.to_dict(), listed)
        packet = found["packet"]
        if got.statements:
            got = replace(got, sources=tuple(SourceState(**{**s, "authors": tuple(s["authors"])}) for s in reading["sources"]))
            packet = reading_packet(got, audience=choice["audience"], language=language, today=now.date())
        if packet:                                       # none when neither the search nor the reading gave anything
            _write(work / "research_packet.json", packet)
        _write(work / "reading.json", reading)
    try:
        reading = mended(reading, listed)
        report = build_report(reading, folder / PAGES, found=found["report"], today=now.date())
        p = assemble(choice, report, reading, language, now, listed)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise PackageError("FILE_DAMAGED", f"{work / 'search.json'} or reading.json has not the expected form ({type(exc).__name__} {exc}); "
                           "delete them and build again") from exc
    save_report(report, work)
    return _finish(p, reading, folder)


def _formed(d: Any, path: Path, right) -> None:
    try:
        if right(d):
            return
    except (KeyError, TypeError, AttributeError):
        pass
    raise PackageError("FILE_DAMAGED", f"{path} has not the expected form; delete it and build again")


def _search(choice: Mapping, work: Path, transport, budget: Budget, also: Sequence[str], forms: Sequence[str]) -> dict:
    title, words = choice["topic"]["title"], " ".join(map(str, choice["topic"].get("words") or []))
    forms = [*forms, *([words] if words and len(title.split()) > LONG_TITLE else [])]
    try:
        packet, report = build_packet(title, questions=choice["questions"], transport=transport, audience=choice["audience"],
                                      cache_dir=work / "cache", also=also, forms=forms, budget=budget)
    except InputRejected as exc:                         # a title that may not be sent: the topic's own addresses are still there
        if exc.code not in ("QUERY_PRIVATE", "QUERY_EMPTY"):
            raise PackageError(exc.code, str(exc)) from exc
        return {"packet": None, "report": {"status": "failed", "topic": title, "sources": [], "searches": [], "searches_planned": None,
                                           "budget_exhausted": False, "queries": [],
                                           "failures": [{"provider": "", "error": exc.code, "message": "the title was not sent to any source"}]}}
    return {"packet": packet, "report": report.to_dict()}


def _to_open(topic: Mapping, report: Mapping, questions: Sequence[str]) -> list[dict]:
    """The topic's own addresses first, originals before copies; a discussion is a lead and is not opened."""
    own = []
    for x in sorted(topic["items"], key=lambda x: bool(x.get("copy_of"))):
        if not isinstance(x.get("url"), str) or not x["url"]:
            continue
        own.append({"url": x["url"], "title": str(x.get("title") or ""), "publisher": str(x.get("publisher") or ""), 
                    "published": str(x.get("published") or "")[:10] or None,
                    "lead_only": source_kind(x["url"])[0] == SOCIAL,
                    "found_by": [{"provider": str(x.get("source") or "topic_radar"), "channel": "topic", "words": topic["title"]}]})
    wanted, seen, turns = stems(" ".join([topic["title"], *questions])), {}, []
    # words of the title count, and a site that had its turn steps back: five pages of one site are one voice
    for x in report["sources"]:
        parts = urlsplit(x["url"])
        host = parts.path.split("/")[1] if parts.hostname == "doi.org" else site(x["url"])          # the number before the slash is the publisher's
        turns.append((2 * seen.get(host, 0) - len(wanted & stems(x["title"])), x))
        seen[host] = seen.get(host, 0) + 1
    turns = [x for _, x in sorted(turns, key=lambda t: t[0])]
    best = {}                                            # the best of every index goes first, so that no kind of source is missing
    for x in turns:
        best.setdefault((x.get("providers") or [""])[0], x)
    best = list(best.values())
    return own[:OWN_FIRST] + best + [x for x in turns if x not in best] + own[OWN_FIRST:]


def _finish(p: dict, reading: Mapping, folder: Path) -> dict:
    outline = outline_of(p, reading)
    p["talking_points"] = talking_points(p, outline)
    p["settings"], p["settings_notes"] = settings(p, folder / "outline.json")
    p["sha256"] = fingerprint(p)
    _write(folder / "outline.json", outline.to_dict())
    problems = check(p, folder)
    if problems:                                         # a fault of this program, never something to hand over
        raise PackageError("CHECK_FAILED", "; ".join(f"{x.code} {x.where}: {x.message}" for x in problems[:5]))
    _write(folder / "outline.md", outline_markdown(outline, check_outline(outline)))
    _write(folder / "talking_points.md", points_markdown(p))
    _write(folder / "visuals.md", visuals_markdown(p))
    _write(folder / "sources.txt", source_list(p))
    _write(folder / "production_settings.json", p["settings"])
    _write(folder / "package.md", to_markdown(p))
    _write(folder / "package.json", p)                   # last: this file says that the package is finished
    return p


def add_paraphrase(folder: str | os.PathLike, claim: str, text: str, by: str) -> dict:
    """A person's own wording of a quote, kept beside the package in paraphrases.json. The program writes none."""
    folder = Path(folder)
    p = _stored(folder / "package.json")
    if p is None:
        raise PackageError("NOT_FINISHED", f"{folder} holds no finished package that can be read")
    _formed(p, folder / "package.json", lambda d: all(isinstance(c["id"], str) for c in d["claims"]))
    if claim not in {c["id"] for c in p["claims"]}:
        raise PackageError("CLAIM_UNKNOWN", f"{claim!r} is not a claim of the package in {folder}")
    if not is_person(by):
        raise PackageError("PARAPHRASE_BY_NOBODY", "only a named person writes a paraphrase, written human:<name>; not a program")
    text = sanitize_text(text, MAX_TEXT).strip()
    if not text:
        raise PackageError("TEXT_EMPTY", "a paraphrase needs text")
    path = folder / "paraphrases.json"
    rows = _stored(path) if path.exists() else []
    if not isinstance(rows, list):
        raise PackageError("FILE_DAMAGED", f"{path} cannot be read and is not replaced")
    row = {"type": "paraphrase", "claim": claim, "text": text, "by": by}
    _write(path, [*rows, row])
    return row
