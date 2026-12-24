"""Text widths from a TrueType file, so a layout can shrink or wrap BEFORE anything is drawn.

libass sizes a font by its Windows line height (OS/2 winAscent + winDescent); `ass_size` converts from the em size
used in the layout. Kerning is ignored (it nearly always makes a line shorter); every drawn line is checked again in
the finished picture.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .problems import AssetSourceError

FAMILIES = (("Segoe UI", "segoeui.ttf", "segoeuib.ttf"), ("Arial", "arial.ttf", "arialbd.ttf"),
            ("DejaVu Sans", "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"))


@dataclass(frozen=True)
class Font:
    family: str
    bold: bool
    units: int
    ascent: int
    descent: int
    advances: dict

    def missing(self, text: str) -> str:
        return "".join(sorted({c for c in text if ord(c) not in self.advances}))

    def width(self, text: str, em: float) -> float:
        return sum(self.advances[ord(c)] for c in text) * em / self.units

    def ass_size(self, em: float) -> float:
        return em * (self.ascent + self.descent) / self.units

    def rise(self, em: float) -> float:
        """Distance from the top of the libass line box to the baseline."""
        return em * self.ascent / self.units


def _cmap(data: bytes, base: int) -> dict[int, int]:
    subtables = {}
    for i in range(struct.unpack_from(">H", data, base + 2)[0]):
        platform, encoding, off = struct.unpack_from(">HHL", data, base + 4 + 8 * i)
        subtables[(platform, encoding)] = base + off
    at = subtables.get((3, 10)) or subtables.get((3, 1)) or subtables.get((0, 3))
    if at is None:
        raise ValueError("no Unicode character map")
    fmt = struct.unpack_from(">H", data, at)[0]
    out: dict[int, int] = {}
    if fmt == 12:
        for i in range(struct.unpack_from(">L", data, at + 12)[0]):
            first, last, gid = struct.unpack_from(">LLL", data, at + 16 + 12 * i)
            out.update((c, gid + c - first) for c in range(first, min(last, first + 0xFFFF) + 1))
    elif fmt == 4:
        n = struct.unpack_from(">H", data, at + 6)[0] // 2
        ends = struct.unpack_from(f">{n}H", data, at + 14)
        starts = struct.unpack_from(f">{n}H", data, at + 16 + 2 * n)
        deltas = struct.unpack_from(f">{n}h", data, at + 16 + 4 * n)
        ro = at + 16 + 6 * n
        offsets = struct.unpack_from(f">{n}H", data, ro)
        for i in range(n):
            for c in range(starts[i], min(ends[i], 0xFFFE) + 1):
                gid = c
                if offsets[i]:
                    gid = struct.unpack_from(">H", data, ro + 2 * i + offsets[i] + 2 * (c - starts[i]))[0]
                    if gid == 0:
                        continue
                out[c] = (gid + deltas[i]) & 0xFFFF
    else:
        raise ValueError(f"character map format {fmt} is not supported")
    return {c: g for c, g in out.items() if g}


def read_font(path: Path, family: str, bold: bool) -> Font:
    try:
        data = Path(path).read_bytes()
        tables = {}
        for i in range(struct.unpack_from(">H", data, 4)[0]):
            tag, _, off, _ = struct.unpack_from(">4sLLL", data, 12 + 16 * i)
            tables[tag] = off
        units = struct.unpack_from(">H", data, tables[b"head"] + 18)[0]
        ascent, descent = struct.unpack_from(">HH", data, tables[b"OS/2"] + 74)
        count = struct.unpack_from(">H", data, tables[b"hhea"] + 34)[0]
        widths = struct.unpack_from(">" + "Hh" * count, data, tables[b"hmtx"])[::2]
        chars = _cmap(data, tables[b"cmap"])
    except (OSError, struct.error, KeyError, ValueError, IndexError) as e:
        raise AssetSourceError("FONT_UNREADABLE", f"{Path(path).name}: {type(e).__name__}") from None
    return Font(family, bold, units, ascent, descent, {c: widths[min(g, count - 1)] for c, g in chars.items()})


def _font_dirs() -> list[Path]:
    return [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", Path("/usr/share/fonts/truetype/dejavu")]


@lru_cache(maxsize=None)
def find_font(bold: bool) -> Font:
    """The first installed family of the list; regular and bold always come from the same family."""
    for folder in _font_dirs():
        for family, regular, heavy in FAMILIES:
            if (folder / regular).is_file() and (folder / heavy).is_file():
                return read_font(folder / (heavy if bold else regular), family, bold)
    raise AssetSourceError("FONT_NOT_FOUND", "none of " + ", ".join(f[0] for f in FAMILIES) + " is installed")
