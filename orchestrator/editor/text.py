"""Text rules: restart detection, keyword matching, fillers, caption chunking. Text is compared, never rewritten."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Sequence

# Signs and units change what is said ("-5" is not "5"), so they count as part of the words.
_TOKEN = re.compile(r"(?:(?<![\w)])[-\u2212\u2013+](?=\d))?[^\W_]+(?:['\u2019-][^\W_]+)*|[%\u2030\u00b0\u20ac$\u00a3<>=\u00d7\u00f7]")
_FILLERS = frozenset("um umm uh uhm erm hm hmm mhm eee ovaj znači".split())
_VOWEL_ENDINGS = ("ima", "ama", "om", "em", "og", "a", "e", "i", "o", "u")


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(norm(text))


def fillers(text: str) -> list[str]:
    return [t for t in tokens(text) if t in _FILLERS]


def classify_repeat(first: str, second: str) -> tuple[str, str] | None:
    """How `second` repeats `first`: ("restart" | "exact" | "similar", why), or None when it does not.

    "restart": `first` breaks off (no sentence end) and `second` says it again and goes on. A first line that ends as
    a finished sentence, or trails off with an ellipsis, may be deliberate, so it is only "similar"."""
    a, b = tokens(first), tokens(second)
    if not a or not b:
        return None
    end = first.rstrip().rstrip("\"'\u201d\u201c\u2019)")
    if a == b:
        if end.endswith(("!", "?", "...", "\u2026")) or second.rstrip().endswith(("!", "?")):
            return "similar", "same words, but the punctuation suggests emphasis or a question"
        return "exact", "the same words are said again"
    broken_word = end.endswith(("-", "\u2013", "\u2014"))
    head = b[:len(a)]
    prefix = len(b) > len(a) and head == a
    if not prefix and broken_word and len(b) >= len(a) and head[:-1] == a[:-1] and head[-1].startswith(a[-1]):
        prefix = True
    if prefix:
        if end.endswith((".", "!", "?", "\u2026")):
            return "similar", "the first line is a finished (or trailing-off) sentence that the next one extends"
        return "restart", "the first line breaks off and the next one says it again in full"
    if len(a) >= 4 and len(b) >= 4:
        ratio = max(SequenceMatcher(None, a, b, autojunk=False).ratio(),
                    SequenceMatcher(None, a, b[:len(a)], autojunk=False).ratio())
        if ratio >= 0.8:
            return "similar", f"word similarity {ratio:.2f}"
    return None


def inner_restart(text: str) -> str | None:
    """A group of 2 to 6 words said twice in a row inside one line ("I want to I want to show")."""
    t = tokens(text)
    for n in range(min(6, len(t) // 2), 1, -1):
        for i in range(len(t) - 2 * n + 1):
            if t[i:i + n] == t[i + n:i + 2 * n]:
                return " ".join(t[i:i + n])
    return None


def _stem(t: str) -> str:
    """Drop one common Croatian case ending or an English plural; short words stay whole to avoid false matches."""
    for e in _VOWEL_ENDINGS:
        if t.endswith(e) and len(t) - len(e) >= 4:
            return t[:-len(e)]
    return t[:-1] if t.endswith("s") and len(t) >= 4 else t


def match_keywords(keywords: Sequence[str], text: str) -> tuple[int, int, int | None]:
    """(keywords found word for word, keywords found in another form, index of the first matching word)."""
    toks = tokens(text)
    stems = [_stem(t) for t in toks]
    exact = inflected = 0
    first: int | None = None
    for k in keywords:
        want = tokens(k)
        if not want:
            continue
        n = len(want)
        hit = next((i for i in range(len(toks) - n + 1) if toks[i:i + n] == want), None)
        if hit is not None:
            exact += 1
        else:
            ws = [_stem(w) for w in want]
            hit = next((i for i in range(len(toks) - n + 1) if stems[i:i + n] == ws), None)
            if hit is None:
                continue
            inflected += 1
        first = hit if first is None else min(first, hit)
    return exact, inflected, first


def chunk_words(text: str, times: Sequence[tuple[int, int]], max_chars: int, max_frames: int,
                min_frames: int = 0) -> list[tuple[str, int, int]]:
    """Split at word boundaries into (exact slice of `text`, start, end). `times`: one (start, end) per word.

    `max_chars` and `max_frames` are limits (only a single word may exceed them). Within them the split that comes closest
    to `min_frames` for every chunk wins, then the fewest chunks, then even lengths and breaks after punctuation: a line that is one
    word too long becomes two balanced captions, not a full one and a flash."""
    spans = [m.span() for m in re.finditer(r"\S+", text)]
    n = len(spans)
    best: list[tuple[int, int, float, int]] = [(0, 0, 0.0, 0)]      # per word count: (missing frames squared, chunks, unevenness, last start)
    for end in range(1, n + 1):
        until = times[end][0] if end < n else times[end - 1][1]     # a chunk stays until the next one appears
        options = []
        for i in range(end - 1, -1, -1):
            chars = spans[end - 1][1] - spans[i][0]
            if i < end - 1 and (chars > max_chars or times[end - 1][1] - times[i][0] > max_frames):
                break
            missing, chunks, uneven, _ = best[i]
            cost = max(0.0, 1 - chars / max_chars) ** 2
            if end < n and text[spans[end - 1][1] - 1] not in ".,;:!?…":
                cost += 0.1
            options.append((missing + max(0, min_frames - (until - times[i][0])) ** 2, chunks + 1, uneven + cost, i))
        best.append(min(options))
    out: list[tuple[str, int, int]] = []
    end = n
    while end:
        i = best[end][3]
        out.append((text[spans[i][0]:spans[end - 1][1]], times[i][0], times[end - 1][1]))
        end = i
    return out[::-1]
