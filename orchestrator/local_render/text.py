"""Titles and captions as an ASS file for libass. Text reaches ffmpeg only through this file, never a command line.

The positions and the caption size come from edit_plan.capability, so both backends place text alike. The ASS clock is
not the video clock: frame n is drawn at n * 0.1 s. ASS times have 10 ms steps, which cannot name every frame at 60 or
120 fps; with this clock they always can.
"""
from __future__ import annotations

import math
import re

from edit_plan.capability import TITLE_CENTERS, caption_center, caption_size

from .layout import TextItem

CLOCK = 10                                   # text-clock frames per second
TITLE_SIZE = 0.08                            # letter height, as a part of the frame's shorter side
FONT = "Arial"                               # has the Croatian letters; libass falls back per glyph if it is missing
_LINE = 1.15                                 # Arial's line height / em; an ASS font size is a line height
_WIDE, _MEAN = 0.68, 0.56                    # estimated letter widths / em, bold: single words and running text
_SIDE_MARGIN, _EDGE_MARGIN = 0.07, 0.04
_BREAKS = re.compile(r"\r\n|[\r\n\v\f\x85\u2028\u2029]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def escape(text: str) -> str:
    r"""Literal text for an ASS dialogue line. `{` would open style commands and `\N`, `\n`, `\h` are breaks and
    spaces, so braces are escaped and a word joiner (invisible) separates a backslash from what follows it."""
    lines = [_CONTROL.sub(" ", x) for x in _BREAKS.split(text)]
    return r"\N".join(x.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}") for x in lines)


def fit(text: str, em: float, width: int, height: int, center_y: float) -> tuple[float, bool]:
    """Shrink (to half at most) until the longest word fits the safe width and all lines fit around the centre.
    Estimated from mean letter widths. Returns the size and whether it is expected to fit."""
    usable = width * (1 - 2 * _SIDE_MARGIN)
    room = 2 * height * (min(center_y, 1 - center_y) - _EDGE_MARGIN)
    longest = max((len(w) for w in text.split()), default=1)
    size = em
    while True:
        lines = sum(max(1, math.ceil(len(x) * _MEAN * size / usable)) for x in _BREAKS.split(text))
        ok = longest * _WIDE * size <= usable and lines * _LINE * size <= room
        if ok or size <= em / 2:
            return max(size, em / 2), ok
        size *= 0.95


def _clock(frame: int) -> str:
    """Half a text-clock frame early, so rounding can never move an edge to a neighbouring frame."""
    cs = max(0, (2 * frame - 1) * 100 // (2 * CLOCK))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def build_ass(items: list[TextItem], width: int, height: int) -> tuple[str, list[str]]:
    """The ASS document (in timeline pixels, frame numbers as time) and the texts that may not fit the frame."""
    margin = round(width * _SIDE_MARGIN)
    out = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 0",
           "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
           "MarginR, MarginV, Encoding",
           f"Style: T,{FONT},40,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,1,0,5,{margin},"
           f"{margin},0,1", "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    tight = []
    for it in items:
        caption = it.position == "caption"
        cx, cy = caption_center(width, height) if caption else TITLE_CENTERS[it.position]
        em = height * caption_size(width, height) if caption else TITLE_SIZE * min(width, height)
        size, ok = fit(it.text, em, width, height, cy)
        if not ok:
            tight.append(it.text)
        tags = (f"{{\\an5\\pos({round(cx * width)},{round((1 - cy) * height)})\\fs{size * _LINE:.1f}"
                f"\\bord{size * 0.07:.1f}}}")
        out.append(f"Dialogue: 0,{_clock(it.start)},{_clock(it.end)},T,,0,0,0,,{tags}{escape(it.text)}")
    return "\n".join(out) + "\n", tight
