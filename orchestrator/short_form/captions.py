"""Verbatim captions in short chunks. Text is only split at spaces; no character is added, removed or changed.

With word times a chunk appears with its first word. Without them the chunks of one transcript entry share its time in
proportion to their length; that is an estimate and is reported as such.
"""
from __future__ import annotations

from typing import Callable, Sequence

_BREAK_AFTER = (".", "!", "?", "…", ",", ";", ":")


def split_text(text: str, max_chars: int, too_short: Callable[[int, int], bool] = lambda first, last: False) -> list[str]:
    """Split at spaces into chunks of at most `max_chars`: as few flashes as possible, then as few chunks as possible,
    evenly filled, with breaks after punctuation where that costs nothing.

    `too_short(first, last)` says whether the words `[first, last)` alone would be shown too briefly. That is only a wish;
    the length limit is not: only a single word that is longer than it stays whole."""
    words = text.split()
    if not words:
        return []
    n = len(words)
    best: list[tuple[int, int, float, int]] = [(0, 0, 0.0, 0)]     # per word count: (flashes, chunks, badness, last start)
    for end in range(1, n + 1):
        options = []
        length = -1
        for start in range(end - 1, -1, -1):
            length += len(words[start]) + 1
            if length > max_chars and start != end - 1:
                break
            flashes, chunks, bad, _ = best[start]
            cost = float(max(0, max_chars - length)) ** 2
            if end < n and not words[end - 1].endswith(_BREAK_AFTER):
                cost += max_chars
            options.append((flashes + too_short(start, end), chunks + 1, bad + cost, start))
        best.append(min(options))
    out: list[str] = []
    end = n
    while end:
        start = best[end][3]
        out.append(" ".join(words[start:end]))
        end = start
    return out[::-1]


def time_chunks(text: str, first: int, last: int, *, max_chars: int, min_frames: int,
                word_starts: Sequence[int] | None = None) -> list[tuple[int, int, str]]:
    """`[(start, end, chunk)]` within the frames `[first, last)`, in order and without holes between chunks.

    `word_starts` (one frame per word of `text.split()`) sets the borders; without it they are estimated. `min_frames` is
    a wish: fast speech gives shorter captions, never wider ones. Only when there are fewer frames than chunks (no speech
    is that fast) do chunks grow, because no word may be dropped."""
    words = text.split()
    if last <= first or not words:
        return []
    if word_starts is not None:
        borders = [min(max(w, first), last) for w in word_starts] + [last]
    else:
        total, letters, borders = sum(map(len, words)), 0, []
        for w in words:
            borders.append(first + (last - first) * letters // total)
            letters += len(w)
        borders.append(last)
    limit = max_chars
    chunks = split_text(text, limit, lambda a, b: borders[b] - borders[a] < min_frames)
    while len(chunks) > last - first:
        limit += 4
        chunks = split_text(text, limit)
    starts, at = [], 0
    for c in chunks:
        starts.append(borders[at])
        at += len(c.split())
    for k in range(1, len(starts)):                         # every chunk is on screen for at least one frame
        starts[k] = max(starts[k], starts[k - 1] + 1)
    for k in range(len(starts) - 1, -1, -1):
        starts[k] = min(starts[k], last - (len(starts) - k))
    return list(zip(starts, [*starts[1:], last], chunks))
