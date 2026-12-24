"""Filling a vertical frame from any source shape with the edit plan's Transform. Exact fractions, no picture is read.

The renderer first scales the source picture w x h to FIT the frame W x H (factor f = min(W/w, H/h)), then applies the
Transform about the frame centre. So with zoom z the drawn picture is S = (w*f*z, h*f*z), and

* filling needs   z >= max(W/(w*f), H/(h*f))        (rounded UP to a permille, so no empty edge can appear);
* a source column at fraction x is drawn at         W/2 + (x - 1/2)*Sx + pan;
* centring it needs  pan = (1/2 - x)*Sx,  limited to +-(Sx - W)/2 so the picture still covers both sides.

Where the subject is comes only from hints (nobody looks at pixels here; `motion.py` can estimate them). Without hints the centre is used and the
framing is reported as unchecked.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

from edit_plan import Transform

HALF = Fraction(1, 2)


@dataclass(frozen=True)
class Hint:
    """The subject in `[start, end)` source frames: its extent as fractions of the source picture's width."""
    start: int
    end: int
    center: Fraction
    left: Fraction
    right: Fraction
    estimated: bool = False             # measured from movement by a program, not stated by a person


@dataclass(frozen=True)
class Piece:
    """Consecutive source frames that are shown with one framing."""
    start: int
    end: int
    hints: tuple[Hint, ...] = ()
    unhinted: int = 0                   # frames without a known subject position


@dataclass(frozen=True)
class Framing:
    layout: str                         # "fill" | "fit" (whole picture, black above and below)
    basis: str                          # "subject_hint" | "subject_hint_partial" | "center_unchecked" | "no_crop_needed"
    transform: Transform | None
    visible: tuple[float, float]        # the part of the source width that is on screen
    scale: float                        # drawn pixels per source pixel; above 1 the picture is enlarged
    flags: tuple[tuple[str, str], ...] = ()


def scaled(size: tuple[int, int], frame: tuple[int, int], zoom_permille: int) -> tuple[Fraction, Fraction]:
    (w, h), (fw, fh) = size, frame
    k = min(Fraction(fw, w), Fraction(fh, h)) * Fraction(zoom_permille, 1000)
    return w * k, h * k


def cover_zoom(size: tuple[int, int], frame: tuple[int, int]) -> int:
    """The smallest zoom (permille) with which the fitted source covers the whole frame."""
    sw, sh = scaled(size, frame, 1000)
    return math.ceil(1000 * max(frame[0] / sw, frame[1] / sh))


def pan_to(x: Fraction, size: tuple[int, int], frame: tuple[int, int], zoom_permille: int) -> int:
    """Pan that brings source column `x` (0..1) as near to the frame centre as the picture's edges allow."""
    sw, _ = scaled(size, frame, zoom_permille)
    limit = max(0, math.floor((sw - frame[0]) / 2))
    return max(-limit, min(limit, round((HALF - x) * sw)))


def visible_window(size: tuple[int, int], frame: tuple[int, int], zoom_permille: int, pan: int) -> tuple[Fraction, Fraction]:
    """Source columns at the left and right edge of the frame, as fractions of the source width (within 0..1)."""
    sw, _ = scaled(size, frame, zoom_permille)
    mid = HALF - pan / sw
    half = frame[0] / sw / 2
    return max(Fraction(0), mid - half), min(Fraction(1), mid + half)


def window_width(size: tuple[int, int], frame: tuple[int, int]) -> Fraction:
    lo, hi = visible_window(size, frame, cover_zoom(size, frame), 0)
    return hi - lo


def _extent(hints: Sequence[Hint]) -> tuple[Fraction, Fraction]:
    return min(h.left for h in hints), max(h.right for h in hints)


def _travel(hints: Sequence[Hint]) -> Fraction:
    return max(h.center for h in hints) - min(h.center for h in hints)


def _within(hints: Sequence[Hint], a: int, b: int) -> tuple[Hint, ...]:
    return tuple(h for h in hints if h.start < b and a < h.end)


def _unhinted(hints: Sequence[Hint], a: int, b: int) -> int:
    """Frames of `[a, b)` for which no hint says where the subject is."""
    n, reach = b - a, a
    for h in sorted(hints, key=lambda h: h.start):
        lo, hi = max(h.start, reach), min(h.end, b)
        if hi > lo:
            n -= hi - lo
            reach = hi
    return n


def split_for_subject(start: int, end: int, pauses: Sequence[tuple[int, int]], hints: Sequence[Hint], *,
                      window: Fraction, max_travel: Fraction, min_piece: int) -> list[Piece]:
    """Cut `[start, end)` where the subject has moved by more than `max_travel`, only in the middle of a pause.

    A piece shorter than `min_piece` frames is joined to its neighbour as long as the subject still fits one window;
    a subject that moves while someone is speaking is never followed by cutting the speech. Positions that are only
    known for the pause around a cut do not count when there are others: that is where the subject is on its way."""
    inner = [(a, b) for a, b in pauses if start < (a + b) // 2 < end]
    bounds = [start, *((a + b) // 2 for a, b in inner), end]
    speech = list(zip([start, *(b for _, b in inner)], [*(a for a, _ in inner), end]))
    out: list[Piece] = []
    for a, b, (from_, to) in zip(bounds, bounds[1:], speech):
        here = _within(hints, from_, to) or _within(hints, a, b)
        unknown = _unhinted(hints, a, b)
        if out:
            prev = out[-1]
            both = tuple(dict.fromkeys(prev.hints + here))
            short = min(prev.end - prev.start, b - a) < min_piece
            same = not prev.hints or not here or _travel(both) <= max_travel
            lo, hi = _extent(both) if both else (Fraction(0), Fraction(0))
            if same or (short and hi - lo <= window):
                out[-1] = Piece(prev.start, b, both, prev.unhinted + unknown)
                continue
        out.append(Piece(a, b, here, unknown))
    return out


def frame_piece(piece: Piece, size: tuple[int, int], frame: tuple[int, int], *, max_travel: Fraction) -> Framing:
    zoom = cover_zoom(size, frame)
    window = window_width(size, frame)
    flags: list[tuple[str, str]] = []

    def result(layout: str, basis: str, z: int, pan: int) -> Framing:
        lo, hi = visible_window(size, frame, z, pan)
        scale = scaled(size, frame, z)[0] / size[0]
        if scale > 1:
            flags.append(("PICTURE_ENLARGED", f"the picture is drawn at {float(scale):.2f} times its own size and "
                                              "will look softer"))
        t = None if (z, pan) == (1000, 0) else Transform(zoom_permille=z, pan_px=pan)
        return Framing(layout, basis, t, (round(float(lo), 4), round(float(hi), 4)), round(float(scale), 4), tuple(flags))

    if scaled(size, frame, zoom)[1] > frame[1] + 2:
        flags.append(("CROPPED_TOP_BOTTOM", "the source is taller than the frame; its top and bottom are cut equally "
                                            "and nobody checked what is there"))
    if window == 1:
        return result("fill", "center_unchecked" if flags else "no_crop_needed", zoom, 0)
    if not piece.hints:
        flags.append(("FRAMING_UNCHECKED", "no subject position is known: the centre of the picture is shown"))
        return result("fill", "center_unchecked", zoom, 0)
    lo, hi = _extent(piece.hints)
    pan = pan_to((lo + hi) / 2, size, frame, zoom)
    a, b = visible_window(size, frame, zoom, pan)
    tolerance = Fraction(1, math.ceil(scaled(size, frame, zoom)[0]))      # one drawn pixel: pan is a whole number
    if lo < a - tolerance or hi > b + tolerance:
        flags.append(("SUBJECT_DOES_NOT_FIT", f"the subject takes {float(hi - lo):.0%} of the picture width and only "
                                              f"{float(window):.0%} would be visible; the whole picture is shown with "
                                              "bars instead"))
        return result("fit", "subject_hint", 1000, 0)
    if _travel(piece.hints) > max_travel:
        flags.append(("SUBJECT_MOVES", "the subject moves without a pause to cut in; one fixed framing covers all "
                                       "known positions"))
    if any(h.estimated for h in piece.hints):
        flags.append(("SUBJECT_ESTIMATED", "the framing follows the place where the picture moves most; nobody checked that this "
                                           "is the subject"))
    basis = "subject_hint"
    if piece.unhinted:
        basis = "subject_hint_partial"
        flags.append(("FRAMING_PARTLY_UNCHECKED", f"{piece.unhinted} of {piece.end - piece.start} frames have no subject "
                                                  "position"))
    return result("fill", basis, zoom, pan)
