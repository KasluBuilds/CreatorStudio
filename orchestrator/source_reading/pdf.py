"""The text of a PDF, page by page, with the optional module `pymupdf`. Without it PDFs are refused.

A PDF from the internet is taken apart by a large native library, so that happens in a separate process: a crash or an
endless loop there is one unread source and never the end of the run.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

from .web import ReadError

MAX_PAGES = 60
MAX_CHARS = 2_000_000
MAX_SECONDS = 60.0

_CHILD = r"""
import json, sys
import pymupdf
pymupdf.TOOLS.mupdf_display_errors(False)
most, chars = int(sys.argv[1]), int(sys.argv[2])
out = {"error": "", "total": 0, "pages": [], "authors": "", "title": "", "language": ""}
try:
    d = pymupdf.open(stream=sys.stdin.buffer.read(), filetype="pdf")
    if d.needs_pass:
        out["error"] = "it is protected with a password"
    else:
        out.update(total=d.page_count, title=(d.metadata or {}).get("title") or "", authors=(d.metadata or {}).get("author") or "",
                   language=d.language or "")
        for i in range(min(most, d.page_count)):
            blocks = [b[4] for b in d[i].get_text("blocks") if b[6] == 0]
            chars -= sum(map(len, blocks))
            if chars < 0:
                break
            out["pages"].append(blocks)
except Exception as e:
    out["error"] = "it is damaged (" + type(e).__name__ + ")"
sys.stdout.write("\n" + json.dumps(out))
"""
_REFERENCES = re.compile(r"(?:\d{1,2}\.?\s*)?(?:references|bibliography|literature cited|works cited|literatura|popis literature|literaturverzeichnis)\s*:?", re.I)


def read_pages(body: bytes) -> dict:
    """{"total": pages in the file, "pages": [[block, ...], ...], "title", "authors", "language"} as the file states them."""
    try:
        done = subprocess.run([sys.executable, "-B", "-P", "-c", _CHILD, str(MAX_PAGES), str(MAX_CHARS)], input=body, capture_output=True,
                              timeout=MAX_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        got = json.loads(done.stdout.rsplit(b"\n", 1)[-1])
    except subprocess.TimeoutExpired:
        raise ReadError("PAGE_NOT_READABLE", f"taking the PDF apart took more than {MAX_SECONDS:g} s") from None
    except (OSError, ValueError):
        raise ReadError("PAGE_NOT_READABLE", "the PDF reader stopped without a result") from None
    if got["error"]:
        raise ReadError("PAGE_NOT_READABLE", f"the PDF cannot be read: {got['error']}")
    return got


def clean_pages(got: dict) -> tuple[list[tuple[int, str]], list[str]]:
    """([(page number, block)], what a person should know). Lines of a block are joined; a hyphen at the end of a line stays,
    because nothing here knows whether it belongs to the word ("15-20" must not become "1520")."""
    blocks, notes, empty = [], [], []
    for number, page in enumerate(got["pages"], 1):
        texts = [re.sub(r"\s+", " ", re.sub(r"([-\u2010])[ \t]*\n\s*", r"\1", b.replace("\u00ad\n", "").replace("\u00ad", ""))).strip().encode("utf-8", "replace").decode("utf-8")
                 for b in page]
        texts = [t for t in texts if t]
        if not texts:
            empty.append(number)
        for t in texts:
            if _REFERENCES.fullmatch(t) and number > 1:
                notes.append(f"stopped at the list of references on page {number}")
                break
            blocks.append((number, t))
        if notes:
            break
    if not blocks:
        raise ReadError("NO_TEXT", f"no text on the {len(got['pages'])} page(s) of the PDF: probably scanned pictures; read it yourself")
    if empty:
        notes.append(f"no text on page(s) {', '.join(map(str, empty[:20]))} of the PDF (perhaps scanned)")
    if len(got["pages"]) < got["total"]:
        notes.append(f"only the first {len(got['pages'])} of {got['total']} pages were read")
    return blocks, notes
