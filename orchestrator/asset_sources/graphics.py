"""Title cards, section labels and simple diagrams, drawn on this computer: no outside licence is involved.

How: the layout is computed here from real font metrics, written as one ASS script (text lines plus vector shapes),
rendered to a PNG by ffmpeg/libass, and then the finished file is read back and checked: size, that every text line
really appeared, that no line runs past its measured end, and that the outer margin is empty. A text that does not
fit even at the smallest size is refused, never clipped.

Words come only from the caller, chart numbers only from the supplied data. Colours: one dark surface, one accent;
every text/background pair is checked for a contrast of at least 4.5:1. Labels are PNGs with alpha on an opaque plate.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import subprocess
import tempfile
import unicodedata
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from .fontmetrics import Font, find_font
from .problems import AssetSourceError

GENERATOR, GENERATOR_VERSION = "asset_sources.graphics", "1"
SIZES = ((1920, 1080), (1080, 1920))
RENDER_TIMEOUT_S = 60
INK, PANEL, TEXT, MUTED, ACCENT, RULE = "12181F", "1F2A35", "F5F2EA", "B9C2CC", "C98500", "3A4754"
MIN_CONTRAST = 4.5
CAP = 0.72                    # height of a capital letter in em; used to centre lines by eye, not by line box
MAX_STEPS, MAX_BARS, MAX_POINTS = 6, 8, 5
Runner = Callable[..., Any]


@dataclass(frozen=True)
class GeneratedGraphic:
    """The file and exactly how it was made. `provenance` alone is enough to make it again."""
    path: str
    sha256: str
    width: int
    height: int
    has_alpha: bool
    provenance: dict

    def to_dict(self) -> dict:
        return asdict(self)


# ---- text ------------------------------------------------------------------------------------------------------
def clean(text: Any, what: str, limit: int = 200) -> str:
    if not isinstance(text, str):
        raise AssetSourceError("TEXT_INVALID", f"{what} must be text")
    text = "".join(" " if c.isspace() else c for c in unicodedata.normalize("NFC", text)
                   if c.isspace() or not unicodedata.category(c).startswith("C"))
    text = " ".join(text.split())
    if not text:
        raise AssetSourceError("TEXT_EMPTY", f"{what} is empty")
    if len(text) > limit:
        raise AssetSourceError("TEXT_TOO_LONG", f"{what} has {len(text)} characters, at most {limit} are possible")
    missing = "".join(sorted(set(find_font(False).missing(text) + find_font(True).missing(text))))
    if missing:
        raise AssetSourceError("TEXT_NOT_RENDERABLE", f"{what} contains characters the font does not have: {missing[:10]!r}")
    return text


def _luminance(hex_colour: str) -> float:
    c = [int(hex_colour[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@dataclass(frozen=True)
class Block:
    """Text broken into lines at one size (em, pixels)."""
    lines: tuple
    em: int
    font: Font
    pitch: float

    @property
    def width(self) -> float:
        return max(self.font.width(line, self.em) for line in self.lines)

    @property
    def height(self) -> float:
        """Visual height: from the capitals of the first line to the last baseline."""
        return (len(self.lines) - 1) * self.pitch + CAP * self.em


def _wrap(words: list[str], font: Font, em: int, width: float) -> Optional[list[str]]:
    lines: list[str] = []
    for w in words:
        if font.width(w, em) > width:
            return None
        joined = f"{lines[-1]} {w}" if lines else w
        if lines and font.width(joined, em) <= width:
            lines[-1] = joined
        else:
            lines.append(w)
    return lines


def fit(text: str, width: float, *, largest: float, smallest: float, max_lines: int, bold: bool = False) -> Block:
    """The largest size at which `text` fits, wrapped into lines of similar length. Refuses rather than overflows."""
    font, words, width = find_font(bold), text.split(" "), width * 0.985
    for em in range(int(largest), int(smallest) - 1, -2):
        lines = _wrap(words, font, em, width)
        if lines is None or len(lines) > max_lines:
            continue
        lo, hi = 0.0, width                                  # narrow the column while the line count stays: balanced
        for _ in range(12):
            mid = (lo + hi) / 2
            trial = _wrap(words, font, em, mid)
            if trial is not None and len(trial) == len(lines):
                lines, hi = trial, mid
            else:
                lo = mid
        return Block(tuple(lines), em, font, em * 1.24)
    raise AssetSourceError("TEXT_DOES_NOT_FIT", f"{text[:60]!r} does not fit in {max_lines} line(s) at a readable size")


def fit_all(texts: Sequence[str], width: float, *, largest: float, smallest: float, max_lines: int,
            bold: bool = False) -> list[Block]:
    """Items of the same kind share one size: the largest that suits all of them."""
    kw = dict(smallest=smallest, max_lines=max_lines, bold=bold)
    em = min(fit(t, width, largest=largest, **kw).em for t in texts)
    return [fit(t, width, largest=em, **kw) for t in texts]


# ---- canvas ----------------------------------------------------------------------------------------------------
class Canvas:
    """Collects shapes and text lines, then writes them as one ASS script."""

    def __init__(self, size: tuple[int, int], background: str = INK, alpha: bool = False):
        if tuple(size) not in SIZES:
            raise AssetSourceError("SIZE_NOT_SUPPORTED", f"{size!r}; possible are {SIZES}")
        self.w, self.h = size
        self.u = min(size) / 1080
        self.background, self.alpha = background, alpha
        self.events: list[str] = []
        self.placed: list[tuple[int, int, int, int, str]] = []      # x0, y0, x1, y1, colour behind

    def _event(self, x: float, y: float, tags: str, body: str) -> None:
        self.events.append(f"Dialogue: 0,0:00:00.00,0:00:10.00,S,,0,0,0,,{{\\an7\\pos({x:.2f},{y:.2f}){tags}}}{body}")

    def _shape(self, x: float, y: float, colour: str, path: str) -> None:
        self._event(x, y, f"\\1c&H{colour[4:6]}{colour[2:4]}{colour[0:2]}&\\p1", path)

    def box(self, x: float, y: float, w: float, h: float, colour: str, radius: float = 0, square_left: bool = False) -> None:
        x, y, w, h = round(x), round(y), round(w), round(h)
        if w < 1 or h < 1:
            return
        r = min(round(radius), w // 2, h // 2)
        k = r * 0.4477                                        # circle approximation with Bezier curves
        left = 0 if square_left else r
        kl = 0 if square_left else k
        self._shape(x, y, colour,
                    f"m {left} 0 l {w - r} 0 b {w - k:.1f} 0 {w} {k:.1f} {w} {r} l {w} {h - r} "
                    f"b {w} {h - k:.1f} {w - k:.1f} {h} {w - r} {h} l {left} {h} "
                    f"b {kl:.1f} {h} 0 {h - kl:.1f} 0 {h - left} l 0 {left} b 0 {kl:.1f} {kl:.1f} 0 {left} 0")

    def disc(self, cx: float, cy: float, r: float, colour: str) -> None:
        self.box(cx - r, cy - r, 2 * r, 2 * r, colour, r)

    def arrow(self, cx: float, cy: float, s: float, colour: str, down: bool) -> None:
        a = f"m 0 0 l {2 * s:.1f} 0 {s:.1f} {s:.1f}" if down else f"m 0 0 l {s:.1f} {s:.1f} 0 {2 * s:.1f}"
        self._shape(cx - (s if down else s / 2), cy - (s / 2 if down else s), colour, a)

    def text(self, block: Block, x: float, cy: float, colour: str, on: str, align: str = "left") -> None:
        """Lines centred vertically on `cy`; `x` is the left edge, the centre or the right edge."""
        if contrast(colour, on) < MIN_CONTRAST:
            raise AssetSourceError("CONTRAST_TOO_LOW", f"{colour} on {on}")
        baseline = cy - block.height / 2 + CAP * block.em
        for i, line in enumerate(block.lines):
            width = block.font.width(line, block.em)
            left = x - {"left": 0, "center": width / 2, "right": width}[align]
            y = baseline + i * block.pitch
            safe = line.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}")
            self._event(left, y - block.font.rise(block.em),
                        f"\\1c&H{colour[4:6]}{colour[2:4]}{colour[0:2]}&\\b{int(block.font.bold)}"
                        f"\\fs{block.font.ass_size(block.em):.2f}", safe)
            self.placed.append((math.floor(left), round(y - CAP * block.em), math.ceil(left + width), round(y), on))

    def script(self) -> str:
        return "\n".join((
            "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {self.w}", f"PlayResY: {self.h}", "WrapStyle: 2",
            "YCbCr Matrix: None", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding",
            f"Style: S,{find_font(False).family},40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,"
            "7,0,0,0,1", "", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", *self.events, ""))


# ---- render and read back --------------------------------------------------------------------------------------
def read_png(data: bytes) -> tuple[int, int, int, list[bytes]]:
    """(width, height, bytes per pixel, rows) of an 8-bit RGB/RGBA PNG whose rows use no prediction filter."""
    try:
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("signature")
        at, idat, head = 8, b"", None
        while at < len(data):
            n, kind = struct.unpack_from(">L4s", data, at)
            body = data[at + 8:at + 8 + n]
            if zlib.crc32(kind + body) != struct.unpack_from(">L", data, at + 8 + n)[0]:
                raise ValueError("checksum")
            head = struct.unpack(">LLBBBBB", body) if kind == b"IHDR" else head
            idat += body if kind == b"IDAT" else b""
            at += 12 + n
        w, h, depth, colour, _, _, interlace = head
        bpp = {2: 3, 6: 4}[colour]
        raw, stride = zlib.decompress(idat), w * bpp + 1
        if depth != 8 or interlace or len(raw) != stride * h or any(raw[::stride]):
            raise ValueError("layout")
        return w, h, bpp, [raw[y * stride + 1:(y + 1) * stride] for y in range(h)]
    except (struct.error, zlib.error, ValueError, KeyError, TypeError, IndexError) as e:
        raise AssetSourceError("RENDER_CHECK_FAILED", f"the PNG cannot be read back ({type(e).__name__}: {e})") from None


def check_png(data: bytes, canvas: Canvas) -> None:
    w, h, bpp, rows = read_png(data)
    if (w, h) != (canvas.w, canvas.h) or (canvas.alpha and bpp != 4):
        raise AssetSourceError("RENDER_CHECK_FAILED", f"got {w}x{h} with {bpp} bytes per pixel")

    def flat(x0: int, x1: int, y0: int, y1: int, colour: bytes) -> bool:
        x0, x1 = max(0, x0), min(w, x1)
        return all(rows[y][x0 * bpp:x1 * bpp] == colour * (x1 - x0) for y in range(max(0, y0), min(h, y1)))

    def pixel(hex_colour: str, a: int) -> bytes:
        return bytes.fromhex(hex_colour) + (bytes([a]) if bpp == 4 else b"")

    back, m = pixel(canvas.background, 0 if canvas.alpha else 255), round(min(w, h) * 0.03)
    if not (flat(0, w, 0, m, back) and flat(0, w, h - m, h, back) and flat(0, m, 0, h, back) and flat(w - m, w, 0, h, back)):
        raise AssetSourceError("RENDER_CHECK_FAILED", "something was drawn into the outer margin")
    for x0, y0, x1, y1, on in canvas.placed:
        behind = pixel(on, 255)
        if flat(x0, x1, y0, y1, behind):
            raise AssetSourceError("RENDER_CHECK_FAILED", "a text line is missing from the picture")
        if not (flat(x0 - 6, x0 - 2, y0, y1, behind) and flat(x1 + 2, x1 + 6, y0, y1, behind)):
            raise AssetSourceError("RENDER_CHECK_FAILED", "a text line is wider than measured")


def provenance_path(png: Path | str) -> Path:
    return Path(png).with_suffix(".provenance.json")


def _render(canvas: Canvas, out: Path, template: str, parameters: dict, runner: Optional[Runner]) -> GeneratedGraphic:
    out = Path(out)
    if out.suffix.lower() != ".png":
        raise AssetSourceError("OUTPUT_NOT_PNG", out.name)
    for p in (out, provenance_path(out)):
        if p.exists():
            raise AssetSourceError("OUTPUT_EXISTS", f"{p.name} exists and is not overwritten")
    fmt = "rgba" if canvas.alpha else "rgb24"
    source = f"color=c=0x{canvas.background}@{0 if canvas.alpha else 1}:s={canvas.w}x{canvas.h}:r=1,format={fmt}"
    with tempfile.TemporaryDirectory(prefix="graphic-") as tmp:
        (Path(tmp) / "card.ass").write_text(canvas.script(), encoding="utf-8")
        args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi", "-i", source,
                "-vf", f"ass=f=card.ass:alpha={int(canvas.alpha)}", "-frames:v", "1", "-update", "1", "-c:v", "png",
                "-pred", "none", "-pix_fmt", fmt, "-map_metadata", "-1", "-bitexact", "card.png"]
        try:
            done = (runner or subprocess.run)(args, cwd=tmp, capture_output=True, timeout=RENDER_TIMEOUT_S, check=False)
        except FileNotFoundError:
            raise AssetSourceError("FFMPEG_UNAVAILABLE", "ffmpeg is not installed or not on PATH") from None
        except (OSError, subprocess.SubprocessError) as e:
            raise AssetSourceError("RENDER_FAILED", type(e).__name__) from None
        made = Path(tmp) / "card.png"
        if done.returncode != 0 or not made.is_file():
            tail = done.stderr.decode("utf-8", "replace") if isinstance(done.stderr, bytes) else str(done.stderr or "")
            raise AssetSourceError("RENDER_FAILED", f"ffmpeg exit {done.returncode}: {' '.join(tail.split())[-200:]}")
        data = made.read_bytes()
    check_png(data, canvas)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "xb") as f:
            f.write(data)
    except FileExistsError:
        raise AssetSourceError("OUTPUT_EXISTS", f"{out.name} exists and is not overwritten") from None
    except OSError as e:
        raise AssetSourceError("OUTPUT_NOT_WRITABLE", f"{out.name}: {type(e).__name__}") from None
    digest = hashlib.sha256(data).hexdigest()
    return GeneratedGraphic(str(out.resolve()), digest, canvas.w, canvas.h, canvas.alpha, {
        "generator": GENERATOR, "generator_version": GENERATOR_VERSION, "template": template, "parameters": parameters,
        "size": [canvas.w, canvas.h], "font_family": find_font(False).family, "sha256": digest,
        "rights": "generated_local"})


# ---- templates -------------------------------------------------------------------------------------------------
def title_card(title: str, out: Path | str, *, subtitle: str = "", size: tuple[int, int] = (1920, 1080),
               runner: Optional[Runner] = None) -> GeneratedGraphic:
    """A full-frame card: accent rule, title, optional subtitle; left aligned, centred vertically."""
    title = clean(title, "title", 160)
    subtitle = clean(subtitle, "subtitle", 200) if subtitle else ""
    c = Canvas(size)
    u, margin, tall = c.u, c.w * 0.1, c.h > c.w
    head = fit(title, c.w - 2 * margin, largest=128 * u, smallest=56 * u, max_lines=6 if tall else 3, bold=True)
    sub = fit(subtitle, c.w - 2 * margin, largest=50 * u, smallest=34 * u, max_lines=4 if tall else 2) if subtitle else None
    gap_rule, gap_sub = 64 * u, 84 * u
    total = 10 * u + gap_rule + head.height + (gap_sub + sub.height if sub else 0)
    y = (c.h - total) / 2
    c.box(margin, y, 132 * u, 10 * u, ACCENT)
    y += 10 * u + gap_rule
    c.text(head, margin, y + head.height / 2, TEXT, INK)
    if sub:
        c.text(sub, margin, y + head.height + gap_sub + sub.height / 2, MUTED, INK)
    return _render(c, Path(out), "title_card", {"title": title, "subtitle": subtitle}, runner)


def label(text: str, out: Path | str, *, subtitle: str = "", size: tuple[int, int] = (1920, 1080),
          runner: Optional[Runner] = None) -> GeneratedGraphic:
    """An overlay with alpha: a plate at the left, above the caption zone (wide) or in the upper part (vertical)."""
    text = clean(text, "label", 100)
    subtitle = clean(subtitle, "subtitle", 120) if subtitle else ""
    c = Canvas(size, alpha=True)
    u, margin, tall = c.u, c.w * 0.06, c.h > c.w
    room = c.w * (0.88 if tall else 0.6) - 100 * u
    head = fit(text, room, largest=58 * u, smallest=36 * u, max_lines=2, bold=True)
    sub = fit(subtitle, room, largest=36 * u, smallest=30 * u, max_lines=2) if subtitle else None
    pad, gap = 38 * u, 34 * u
    height = 2 * pad + head.height + (gap + sub.height if sub else 0)
    width = max(head.width, sub.width if sub else 0) + 100 * u
    top = c.h * 0.12 if tall else c.h * 0.76 - height
    c.box(margin, top, width, height, INK)
    c.box(margin, top, 12 * u, height, ACCENT)
    c.text(head, margin + 50 * u, top + pad + head.height / 2, TEXT, INK)
    if sub:
        c.text(sub, margin + 50 * u, top + pad + head.height + gap + sub.height / 2, MUTED, INK)
    return _render(c, Path(out), "label", {"text": text, "subtitle": subtitle}, runner)


ARROWS = {"right": (1, 0), "down": (0, 1), "left": (-1, 0), "up": (0, -1)}


def arrow(out: Path | str, *, direction: str = "right", size: tuple[int, int] = (1920, 1080),
          runner: Optional[Runner] = None) -> GeneratedGraphic:
    """An overlay with alpha: one curved arrow in the middle of the frame, to be moved and scaled in the edit.
    The shaft is thin at its tail and grows towards the head; a dark outline keeps it visible on light pictures."""
    if direction not in ARROWS:
        raise AssetSourceError("DIRECTION_UNKNOWN", f"{direction!r}; possible are {', '.join(ARROWS)}")
    c, (dx, dy) = Canvas(size, alpha=True), ARROWS[direction]
    s, n, upper, lower = 300 * c.u, 24, [], []
    a, b, tip = (-1.0, 0.42), (-0.15, -0.62), (0.62, 0.0)                    # tail, bend, end of the shaft; the head follows its slope
    for i in range(n + 1):
        t = i / n
        x, y = ((1 - t) ** 2 * p + 2 * t * (1 - t) * q + t * t * r for p, q, r in zip(a, b, tip))
        tx, ty = (2 * (1 - t) * (q - p) + 2 * t * (r - q) for p, q, r in zip(a, b, tip))
        long, half = math.hypot(tx, ty), 0.022 + 0.058 * t
        tx, ty = tx / long, ty / long
        upper.append((x + ty * half, y - tx * half))
        lower.append((x - ty * half, y + tx * half))
    head = [(tip[0] + ty * 0.24, tip[1] - tx * 0.24), (tip[0] + tx * 0.42, tip[1] + ty * 0.42), (tip[0] - ty * 0.24, tip[1] + tx * 0.24)]
    turned = [(x * dx - y * dy, x * dy + y * dx) for x, y in (*upper, *head, *reversed(lower))]
    left, top = min(x for x, _ in turned), min(y for _, y in turned)
    right, low = max(x for x, _ in turned), max(y for _, y in turned)
    points = [f"{(x - left) * s:.1f} {(y - top) * s:.1f}" for x, y in turned]
    c._event((c.w - (right - left) * s) / 2, (c.h - (low - top) * s) / 2,
             f"\\1c&H{ACCENT[4:6]}{ACCENT[2:4]}{ACCENT[0:2]}&\\3c&H{INK[4:6]}{INK[2:4]}{INK[0:2]}&\\bord{7 * c.u:.1f}\\p1",
             f"m {points[0]} l {' '.join(points[1:])}")
    return _render(c, Path(out), "arrow", {"direction": direction}, runner)


def _heading(c: Canvas, title: str, margin: float) -> float:
    """Draws the optional diagram title and returns where the content may start."""
    if not title:
        return c.h * 0.1
    head = fit(title, c.w - 2 * margin, largest=68 * c.u, smallest=42 * c.u, max_lines=3 if c.h > c.w else 2, bold=True)
    top = c.h * 0.1
    c.text(head, margin, top + head.height / 2, TEXT, INK)
    return top + head.height + 76 * c.u


def _steps(c: Canvas, title: str, items: list[str]) -> None:
    """Numbered cards: one column in a vertical frame, otherwise one row, or two rows from five steps on."""
    u, tall, n = c.u, c.h > c.w, len(items)
    margin = c.w * (0.08 if tall else 0.06)
    top, bottom, gap, r = _heading(c, title, margin), c.h * 0.9, 56 * u, 34 * u
    cols = 1 if tall else n if n <= 4 else 3
    rows = math.ceil(n / cols)
    room = (bottom - top - gap * (rows - 1)) / rows                      # height one card may have
    w = c.w - 2 * margin if tall else min((c.w - 2 * margin - gap * (cols - 1)) / cols, 560 * u)
    numbers = fit_all([str(i + 1) for i in range(n)], 2 * r, largest=36 * u, smallest=30 * u, max_lines=1, bold=True)
    extra = 96 * u if tall else 2 * r + (150 if rows == 1 else 110) * u  # card height besides the text
    for largest in range(int(48 * u), int(30 * u) - 1, -2):
        blocks = fit_all(items, w - (190 if tall else 56) * u, largest=largest, smallest=30 * u, max_lines=3 if tall else 5)
        h = max(b.height for b in blocks) + extra
        if h <= room:
            break
    else:
        raise AssetSourceError("TEXT_DOES_NOT_FIT", "the steps need more room than the frame has")
    left = (c.w - cols * w - (cols - 1) * gap) / 2
    first = top + (bottom - top - rows * h - (rows - 1) * gap) / 2
    for i, (number, block) in enumerate(zip(numbers, blocks)):
        x, y = left + (i % cols) * (w + gap), first + (i // cols) * (h + gap)
        c.box(x, y, w, h, PANEL, 14 * u)
        cx, cy = (x + 76 * u, y + h / 2) if tall else (x + w / 2, y + 46 * u + r)
        c.disc(cx, cy, r, ACCENT)
        c.text(number, cx, cy, INK, ACCENT, "center")
        if tall:
            c.text(block, x + 144 * u, y + h / 2, TEXT, PANEL)
        else:
            under = cy + r
            c.text(block, cx, under + (y + h - 14 * u - under) / 2, TEXT, PANEL, "center")
        if i < n - 1 and tall:
            c.arrow(x + w / 2, y + h + gap / 2, 15 * u, MUTED, True)
        elif i < n - 1 and i % cols < cols - 1:
            c.arrow(x + w + gap / 2, y + h / 2, 15 * u, MUTED, False)


def _comparison(c: Canvas, title: str, sides: list[tuple[str, list[str]]]) -> None:
    u, tall = c.u, c.h > c.w
    margin, gap, pad = c.w * (0.08 if tall else 0.06), 48 * u, 52 * u
    top, bottom = _heading(c, title, margin), c.h * 0.9
    w = c.w - 2 * margin if tall else (c.w - 2 * margin - gap) / 2
    room = (bottom - top - gap) / 2 if tall else bottom - top
    heads = fit_all([s[0] for s in sides], w - 2 * pad, largest=54 * u, smallest=36 * u, max_lines=2, bold=True)
    head_h = max(b.height for b in heads)
    for largest in range(int(44 * u), int(28 * u) - 1, -2):   # one size for all points; shrink until both panels fit
        points = fit_all([p for s in sides for p in s[1]], w - 2 * pad - 44 * u, largest=largest, smallest=28 * u, max_lines=3)
        space = points[0].em * 1.0
        split = [points[:len(sides[0][1])], points[len(sides[0][1]):]]
        need = max(sum(b.height + space for b in side) for side in split) + head_h + 2 * pad + 56 * u - space
        if need <= room:
            break
    else:
        raise AssetSourceError("TEXT_DOES_NOT_FIT", "the comparison needs more room than the frame has")
    x, y = margin, top + (bottom - top - (2 * need + gap if tall else need)) / 2
    for head, side in zip(heads, split):
        c.box(x, y, w, need, PANEL, 14 * u)
        c.text(head, x + pad, y + pad + head_h / 2, TEXT, PANEL)
        c.box(x + pad, y + pad + head_h + 24 * u, 84 * u, 6 * u, ACCENT)
        line = y + pad + head_h + 56 * u
        for b in side:
            c.disc(x + pad + 8 * u, line + CAP * b.em / 2, 8 * u, ACCENT)
            c.text(b, x + pad + 44 * u, line + b.height / 2, TEXT, PANEL)
            line += b.height + space
        x, y = (x, y + need + gap) if tall else (x + w + gap, y)


def _bars(c: Canvas, title: str, unit: str, items: list[tuple[str, str, float]]) -> None:
    """One series, so one colour and no legend; bars start at zero and carry the number exactly as supplied."""
    u, tall = c.u, c.h > c.w
    margin = c.w * (0.08 if tall else 0.06)
    top, bottom, thick = _heading(c, title, margin), c.h * 0.9, 44 * u
    values = fit_all([shown + unit for _, shown, _ in items], c.w * 0.3, largest=44 * u, smallest=34 * u, max_lines=1, bold=True)
    value_w = max(b.width for b in values) + 40 * u
    names = fit_all([i[0] for i in items], c.w - 2 * margin if tall else c.w * 0.26, largest=42 * u, smallest=30 * u, max_lines=2)
    name_w = 0 if tall else max(b.width for b in names) + 36 * u
    row = max(b.height for b in names) + (thick + 88 * u if tall else 34 * u)
    row = max(row, thick + 34 * u)
    if row * len(items) > bottom - top:
        raise AssetSourceError("TEXT_DOES_NOT_FIT", "the chart needs more room than the frame has")
    row = min(row * 1.5, (bottom - top) / len(items))
    y, x0 = top + (bottom - top - row * len(items)) / 2, margin + name_w
    length, peak = c.w - margin - value_w - x0, max(v for _, _, v in items) or 1.0
    for (_, _, v), name, value in zip(items, names, values):
        cy = y + row / 2
        if tall:
            block_h = name.height + 26 * u + thick
            c.text(name, margin, cy - block_h / 2 + name.height / 2, TEXT, INK)
            cy += (block_h - thick) / 2
        else:
            c.text(name, x0 - 36 * u, cy, TEXT, INK, "right")
        c.box(x0, cy - thick / 2, length * v / peak, thick, ACCENT, 6 * u, square_left=True)
        c.text(value, x0 + length * v / peak + 24 * u, cy, TEXT, INK)
        if tall:
            c.box(x0 - 3 * u, cy - thick / 2 - 6 * u, 3 * u, thick + 12 * u, MUTED)
        y += row
    if not tall:
        c.box(x0 - 3 * u, y - row * len(items) + 8 * u, 3 * u, row * len(items) - 16 * u, MUTED)


def _number(value: Any) -> tuple[str, float]:
    """(text exactly as supplied, value). Accepts a number, or text such as "12,5"."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise AssetSourceError("CHART_VALUE_INVALID", f"a value of type {type(value).__name__} is not a number")
    if isinstance(value, int) and not 0 <= value < 10**12:
        raise AssetSourceError("CHART_VALUE_INVALID", "bars need numbers from zero to below 10^12")
    shown = value.strip() if isinstance(value, str) else str(value)
    if isinstance(value, str) and not re.fullmatch(r"\d{1,12}(?:[.,]\d{1,6})?", shown):
        raise AssetSourceError("CHART_VALUE_INVALID", f"{shown[:30]!r} is not a plain number from zero upwards")
    if isinstance(value, str) and re.fullmatch(r"0*[1-9]\d*[.,]\d{3}", shown):
        raise AssetSourceError("CHART_VALUE_AMBIGUOUS", f"{shown!r} may mean thousands or a decimal; write it without a "
                                                        "thousands separator, or with another number of decimals")
    v = float(shown.replace(",", "."))
    if not math.isfinite(v) or v < 0 or len(shown) > 16:
        raise AssetSourceError("CHART_VALUE_INVALID", f"{shown[:30]!r}: bars need finite numbers from zero upwards")
    return shown, v


def _items(value: Any, what: str, low: int, high: int) -> list:
    if not isinstance(value, (list, tuple)) or not low <= len(value) <= high:
        raise AssetSourceError("DIAGRAM_DATA_INVALID", f"{what} must be a list of {low} to {high} entries")
    return list(value)


def diagram(spec: Mapping[str, Any], out: Path | str, *, size: tuple[int, int] = (1920, 1080),
            runner: Optional[Runner] = None) -> GeneratedGraphic:
    """`spec` is one of
      {"type": "steps", "title"?, "items": [text, ...]}
      {"type": "comparison", "title"?, "left": {"title", "items"}, "right": {"title", "items"}}
      {"type": "bars", "title"?, "unit"?, "items": [{"label", "value"}, ...]}"""
    if not isinstance(spec, Mapping):
        raise AssetSourceError("DIAGRAM_DATA_INVALID", "the diagram data must be an object")
    kind = spec.get("type")
    allowed = {"steps": {"items"}, "comparison": {"left", "right"}, "bars": {"items", "unit"}}
    if kind not in allowed or set(spec) - allowed[kind] - {"type", "title"}:
        raise AssetSourceError("DIAGRAM_DATA_INVALID", f"type must be one of {sorted(allowed)} with only its own fields")
    c = Canvas(size)
    title = clean(spec["title"], "diagram title", 140) if spec.get("title") else ""
    used: dict[str, Any] = {"type": kind, "title": title}
    if kind == "steps":
        used["items"] = [clean(t, "step", 90) for t in _items(spec.get("items"), "steps", 2, MAX_STEPS)]
        _steps(c, title, used["items"])
    elif kind == "comparison":
        sides = []
        for key in ("left", "right"):
            side = spec.get(key)
            if not isinstance(side, Mapping) or set(side) != {"title", "items"}:
                raise AssetSourceError("DIAGRAM_DATA_INVALID", f"{key} needs a title and items")
            sides.append((clean(side["title"], f"{key} title", 60),
                          [clean(t, "point", 110) for t in _items(side["items"], f"{key} items", 1, MAX_POINTS)]))
            used[key] = {"title": sides[-1][0], "items": sides[-1][1]}
        _comparison(c, title, sides)
    else:
        rows = []
        for item in _items(spec.get("items"), "bars", 2, MAX_BARS):
            if not isinstance(item, Mapping) or set(item) != {"label", "value"}:
                raise AssetSourceError("DIAGRAM_DATA_INVALID", "every bar needs a label and a value")
            rows.append((clean(item["label"], "bar label", 60), *_number(item["value"])))
        unit = " " + clean(spec["unit"], "unit", 12) if spec.get("unit") else ""
        used.update(unit=unit.strip(), items=[{"label": n, "value": shown} for n, shown, _ in rows])
        _bars(c, title, unit, rows)
    return _render(c, Path(out), "diagram", used, runner)


def parse_diagram(text: str) -> Optional[dict]:
    """Diagram data written out in a description, or None. Nothing is guessed: only these three forms are read.
      "Title: first -> second -> third"      "Title: A = 3 kg; B = 12,5 kg"      "Title: A: x; y | B: z; w" """
    title, _, body = text.rpartition(": ") if "|" not in text else ("", "", text)
    if "->" in text or "\u2192" in text:
        title, _, body = text.partition(": ") if ": " in text.split("->")[0].split("\u2192")[0] else ("", "", text)
        items = [s.strip() for s in re.split(r"->|\u2192", body)]
        # "Show the -> icon" is a sentence with an arrow in it: two steps count only under a title.
        return {"type": "steps", "title": title.strip(), "items": items} if title.strip() or len(items) > 2 else None
    if "|" in text:
        halves = text.split("|")
        if len(halves) != 2 or halves[0].count(": ") not in (1, 2) or halves[1].count(": ") != 1:
            return None
        *title_part, left_title, left = halves[0].split(": ")
        right_title, right = halves[1].split(": ")
        side = lambda t, items: {"title": t.strip(), "items": [i.strip() for i in items.split(";") if i.strip()]}
        return {"type": "comparison", "title": "".join(title_part).strip(), "left": side(left_title, left),
                "right": side(right_title, right)}
    found = [re.fullmatch(r"\s*([^=;]+?)\s*=\s*(\d+(?:[.,]\d+)?)\s*([^\d;=]*?)\s*", p) for p in body.split(";") if p.strip()]
    if len(found) >= 2 and all(found) and len({m[3] for m in found}) == 1:
        return {"type": "bars", "title": title.strip(), "unit": found[0][3],
                "items": [{"label": m[1], "value": m[2]} for m in found]}
    return None


def write_provenance(graphic: GeneratedGraphic) -> Path:
    """`<name>.provenance.json` beside the picture. An existing record is never replaced."""
    p = provenance_path(graphic.path)
    text = json.dumps(graphic.provenance, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(p, "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except FileExistsError:
        if p.read_bytes() != text.encode("utf-8"):
            raise AssetSourceError("OUTPUT_EXISTS", f"{p.name} exists with other content and is not overwritten") from None
    return p
