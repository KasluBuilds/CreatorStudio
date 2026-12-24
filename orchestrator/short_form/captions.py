"""Verbatim captions in short chunks. Text is only split at spaces; no character is added, removed or changed.

With word times a chunk appears with its first word. Without them the chunks of one transcript entry share its time in
proportion to their length; that is an estimate and is reported as such.
"""
from __future__ import annotations

from typing import Sequence

_BREAK_AFTER = (".", "!", "?", "…", ",", ";", ":")


def split_text(text: str, max_chars: int) -> list[str]:
    """Split at spaces into chunks of at most `max_chars`, evenly filled, preferring a break after punctuation.
    A single word longer than the limit stays whole."""
    words = text.split()
    if not words:
        return []
    n = len(words)
    best: list[tuple[int, float, int]] = [(0, 0.0, 0)]      # per word count: (chunks, badness, start of last chunk)
    for end in range(1, n + 1):
        options = []
        length = -1
        for start in range(end - 1, -1, -1):
            length += len(words[start]) + 1
            if length > max_chars and start != end - 1:
                break
            chunks, bad, _ = best[start]
            cost = float(max(0, max_chars - length)) ** 2
            if end < n and not words[end - 1].endswith(_BREAK_AFTER):
                cost += max_chars
            options.append((chunks + 1, bad + cost, start))
        best.append(min(options))
    out: list[str] = []
    end = n
    while end:
        start = best[end][2]
        out.append(" ".join(words[start:end]))
        end = start
    return out[::-1]


def time_chunks(text: str, first: int, last: int, *, max_chars: int, min_frames: int,
                word_starts: Sequence[int] | None = None) -> list[tuple[int, int, str]]:
    """`[(start, end, chunk)]` within the frames `[first, last)`, in order and without holes between chunks.

    `word_starts` (one frame per word of `text.split()`) sets the borders; without it they are estimated. Speech too
    fast for `min_frames` per chunk gets fewer, longer chunks instead of flashes."""
    if last <= first:
        return []
    limit = max_chars
    while True:
        chunks = split_text(text, limit)
        edges = _edges(chunks, first, last, word_starts)
        if len(chunks) <= 1 or min(b - a for a, b in zip(edges, edges[1:])) >= min_frames:
            return [(a, b, c) for a, b, c in zip(edges, edges[1:], chunks)]
        limit += 4


def _edges(chunks: Sequence[str], first: int, last: int, word_starts: Sequence[int] | None) -> list[int]:
    out, words, letters, total = [], 0, 0, sum(map(len, chunks))
    for c in chunks:
        if word_starts is not None:
            out.append(min(max(word_starts[words], first), last - 1))
        else:
            out.append(first + (last - first) * letters // total)
        words += len(c.split())
        letters += len(c)
    return out + [last]
