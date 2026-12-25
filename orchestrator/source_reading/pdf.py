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
MAX_MEMORY = 800 * 1024 * 1024       # a small file can unpack to any size

# The process limits itself before it opens the file. When that is not possible the time limit remains.
_GUARD = r"""
import sys
def limit(most):
    if sys.platform != "win32":
        import resource
        return resource.setrlimit(resource.RLIMIT_AS, (most, most))
    import ctypes as c
    class Limits(c.Structure):                       # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", c.c_int64 * 2), ("flags", c.c_uint32), ("sets", c.c_size_t * 2), ("active", c.c_uint32), ("affinity", c.c_size_t),
                    ("classes", c.c_uint32 * 2), ("io", c.c_uint64 * 6), ("process", c.c_size_t), ("others", c.c_size_t * 3)]
    k = c.WinDLL("kernel32")
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = c.c_void_p
    k.SetInformationJobObject.argtypes = [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32]
    k.AssignProcessToJobObject.argtypes = [c.c_void_p, c.c_void_p]
    x = Limits(flags=0x100, process=most)
    job = k.CreateJobObjectW(None, None)
    k.SetInformationJobObject(job, 9, c.byref(x), c.sizeof(x)) and k.AssignProcessToJobObject(job, k.GetCurrentProcess())
try:
    limit(int(sys.argv[3]))
except Exception:
    pass
"""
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
    short = isinstance(e, MemoryError) or any(w in str(e).lower() for w in ("alloc", "memory"))       # "realloc (536870912 bytes) failed"
    out["error"] = "it needs more memory than it may have" if short else "it is damaged (" + type(e).__name__ + ")"
sys.stdout.write("\n" + json.dumps(out))
"""
_REFERENCES = re.compile(r"(?:\d{1,2}\.?\s*)?(?:references|bibliography|literature cited|works cited|literatura|popis literature|literaturverzeichnis)\s*:?", re.I)


_YEAR = re.compile(r"(?<!\d)(?:1[89]|20)\d\d(?!\d)")


def read_pages(body: bytes) -> dict:
    """{"total": pages in the file, "pages": [[block, ...], ...], "title", "authors", "language"} as the file states them."""
    try:
        done = subprocess.run([sys.executable, "-B", "-P", "-c", _GUARD + _CHILD, str(MAX_PAGES), str(MAX_CHARS), str(MAX_MEMORY)], input=body, capture_output=True,
                              timeout=MAX_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        got = json.loads(done.stdout.rsplit(b"\n", 1)[-1])
    except subprocess.TimeoutExpired:
        raise ReadError("PAGE_NOT_READABLE", f"taking the PDF apart took more than {MAX_SECONDS:g} s") from None
    except (OSError, ValueError):
        raise ReadError("PAGE_NOT_READABLE", "the PDF reader stopped without a result (a damaged file, or one that needs too much memory)") from None
    if got["error"]:
        raise ReadError("PAGE_NOT_READABLE", f"the PDF cannot be read: {got['error']}")
    return got


def clean_pages(got: dict) -> tuple[list[tuple[int, str]], list[str]]:
    """([(page number, block)], what a person should know). Lines of a block are joined; a hyphen at the end of a line stays,
    because nothing here knows whether it belongs to the word ("15-20" must not become "1520")."""
    rows, notes, empty = [], [], []
    for number, page in enumerate(got["pages"], 1):
        texts = [re.sub(r"\s+", " ", re.sub(r"([-\u2010])[ \t]*\n\s*", r"\1", b.replace("\u00ad\n", "").replace("\u00ad", ""))).strip().encode("utf-8", "replace").decode("utf-8")
                 for b in page]
        texts = [t for t in texts if t]
        if not texts:
            empty.append(number)
        rows += [(number, t) for t in texts]
    blocks = rows
    for i, (number, t) in reversed(list(enumerate(rows))):
        after = [x for _, x in rows[i + 1:i + 21] if len(x.split()) >= 5]
        # a table of contents has this line too; in a list of references most entries name a year
        if _REFERENCES.fullmatch(t) and i and after and sum(bool(_YEAR.search(x)) for x in after) >= len(after) / 2:
            blocks = rows[:i]
            notes.append(f"stopped at the list of references on page {number} of {got['total']}")
            break
    if not blocks:
        raise ReadError("NO_TEXT", f"no text on the {len(got['pages'])} page(s) of the PDF: probably scanned pictures; read it yourself")
    if empty:
        notes.append(f"no text on page(s) {', '.join(map(str, empty[:20]))} of the PDF (perhaps scanned)")
    if len(got["pages"]) < got["total"]:
        notes.append(f"only the first {len(got['pages'])} of {got['total']} pages were read")
    return blocks, notes
