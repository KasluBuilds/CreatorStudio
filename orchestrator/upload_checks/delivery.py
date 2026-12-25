"""Does a finished file fit the place it is meant for? Nothing is uploaded, and a pass is no promise that the platform takes it."""
from __future__ import annotations

import os
import re
import struct
from fractions import Fraction
from pathlib import Path
from typing import Mapping

from creator_state import media

from .incoming import Played, add_played, play
from .model import LOOK, REFUSED, UNKNOWN, FileReport
from .platforms import PLATFORMS, Place


def moov_first(path) -> bool | None:
    """Whether the index of an mp4/mov file lies before its pictures; None when the file is not built that way."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        at = 0
        while at + 8 <= size:
            f.seek(at)
            head = f.read(16)
            n, kind = struct.unpack(">I4s", head[:8])
            if kind in (b"moov", b"mdat"):
                return kind == b"moov"
            if n == 1 and len(head) == 16:
                n = struct.unpack(">Q", head[8:])[0]
            if n < 8:
                return None
            at += n
    return None


def _container(path, format_name: str | None) -> str:
    names = (format_name or "").split(",")
    if "mp4" in names or "mov" in names:
        return "mov" if str(path).lower().endswith(".mov") else "mp4"
    return "webm" if "webm" in names and str(path).lower().endswith(".webm") else names[0] or "unknown"


def _must(limit) -> str:
    return LOOK if limit.note == "recommended" else REFUSED


def _file(r: FileReport, path: Path, place: Place, info: dict) -> None:
    f, v, a = r.facts, (info["video"] or [None])[0], (info["audio"] or [None])[0]
    if f["bytes"] > place.max_bytes.value:
        r.add("FILE_TOO_LARGE", REFUSED, f"{f['bytes'] / 1e6:.0f} MB; {place.name} takes {place.max_bytes.value / 1e6:.0f} MB")
    length = info["container"]["duration_seconds"]
    f["duration_s"] = length
    if not length:
        r.add("NO_LENGTH", REFUSED, "the file does not say how long it is")
    else:
        if length > place.max_duration_s.value:
            r.add("TOO_LONG", REFUSED, f"{length:.1f} s; the limit is {place.max_duration_s.value:.0f} s")
        elif place.caution_over_s and length > place.caution_over_s.value:
            r.add("LONG_FOR_THIS_PLACE", LOOK, f"{length:.0f} s: {place.caution_over_s.note}")
        if place.min_duration_s and length < place.min_duration_s.value:
            r.add("TOO_SHORT", REFUSED, f"{length:.1f} s; at least {place.min_duration_s.value:.0f} s are needed")
    f["container"] = _container(path, info["container"]["format_name"])
    if f["container"] not in place.containers.value:
        r.add("CONTAINER", _must(place.containers), f"{f['container']} instead of {' or '.join(place.containers.value)}")
    if v is None:
        r.add("NO_PICTURE", REFUSED, "the file has no picture")
    else:
        f |= {"width": v["display_width"], "height": v["display_height"], "codec": v["codec"], "frame_rate": v["frame_rate"]["fps"]}
        if v["codec"] not in place.video_codecs.value:
            r.add("PICTURE_CODEC", _must(place.video_codecs), f"{v['codec']} instead of {' or '.join(place.video_codecs.value)}")
        if place.vertical and (v["display_width"] or 0) > (v["display_height"] or 0):
            r.add("NOT_UPRIGHT", REFUSED, f"{v['display_width']}x{v['display_height']} is a wide picture")
        w, h = v["display_width"] or 0, v["display_height"] or 0
        if not w or not h:
            r.add("NO_PICTURE_SIZE", REFUSED, "the size of the picture is unknown")
        elif place.max_width and w > place.max_width.value:
            r.add("PICTURE_SIZE", REFUSED, f"{w}x{h}; {place.name} takes at most {place.max_width.value} pixels in width")
        elif place.sides and not (place.sides.value[0] <= min(w, h) and max(w, h) <= place.sides.value[1]):
            r.add("PICTURE_SIZE", REFUSED, f"{w}x{h}; {place.name} takes {place.sides.value[0]} to {place.sides.value[1]} pixels for each side")
        rate = v["frame_rate"]["fps_rational"]
        if rate is None:
            r.add("FRAME_RATE_UNKNOWN", UNKNOWN, "the frame rate is not constant or not stated")
        elif place.frame_rates and place.frame_rates.value and not place.frame_rates.value[0] <= Fraction(rate) <= place.frame_rates.value[1]:
            r.add("FRAME_RATE", REFUSED, f"{v['frame_rate']['fps']} pictures per second; {place.name} takes {place.frame_rates.value[0]} to {place.frame_rates.value[1]}")
        if place.only_420 and "420" not in (v["pix_fmt"] or "") and v["pix_fmt"] not in ("nv12", "p010le"):
            r.add("PIXEL_FORMAT", REFUSED, f"{v['pix_fmt']}; {place.name} takes only 4:2:0 colour")
        elif v["pix_fmt"] not in ("yuv420p", "yuvj420p"):
            r.add("PIXEL_FORMAT", LOOK, f"{v['pix_fmt']}: some players show only yuv420p")
        if place.max_bit_rate:
            speed = v["bit_rate"] or (f["bytes"] * 8 / length if length else None)
            if speed is None:
                r.add("BIT_RATE_UNKNOWN", UNKNOWN, "the data rate of the picture is unknown")
            elif speed > place.max_bit_rate.value:
                r.add("BIT_RATE", REFUSED, f"{speed / 1e6:.0f} Mbit/s; the limit is {place.max_bit_rate.value / 1e6:.0f}")
    if a is None:
        r.add("NO_SOUND", LOOK, "the file has no sound")
    else:
        f |= {"audio_codec": a["codec"], "sample_rate": a["sample_rate"]}
        if place.audio_codecs and a["codec"] not in place.audio_codecs.value:
            r.add("SOUND_CODEC", _must(place.audio_codecs), f"{a['codec']} instead of {' or '.join(place.audio_codecs.value)}")
        if place.max_channels and (a["channels"] or 0) > place.max_channels.value:
            r.add("CHANNELS", REFUSED, f"{a['channels']} sound channels; {place.name} takes at most {place.max_channels.value}")
        if place.max_audio_rate and (a["sample_rate"] or 0) > place.max_audio_rate.value:
            r.add("SAMPLE_RATE", _must(place.max_audio_rate), f"{a['sample_rate']} Hz; the limit is {place.max_audio_rate.value} Hz")
    if place.fast_start and f["container"] in ("mp4", "mov") and not moov_first(path):
        r.add("INDEX_AT_THE_END", _must(place.fast_start), "the index of the file is not at the front", "write it again with -movflags +faststart")


def _texts(r: FileReport, place: Place, about: Mapping) -> None:
    title, text, tags = about.get("title"), about.get("text"), about.get("tags") or []
    utf16 = lambda s: len(s.encode("utf-16-le")) // 2
    if place.title_max:
        if not title or not title.strip():
            r.add("NO_TITLE", REFUSED, "a title is needed")
        elif len(title) > place.title_max.value:
            r.add("TITLE_TOO_LONG", REFUSED, f"{len(title)} letters; the limit is {place.title_max.value}")
    size = utf16(text or "") if place.key == "tiktok" else len(text or "")
    if size > place.text_max.value:
        r.add("TEXT_TOO_LONG", REFUSED, f"the {place.text_name} has {size} letters; the limit is {place.text_max.value}")
    if place.title_max and re.search(r"[<>]", (title or "") + (text or "")):
        r.add("TEXT_CHARACTER", REFUSED, "< and > are not allowed in title and description")
    if place.tags_max and tags:
        size = sum(len(t) + 2 * (" " in t) for t in tags) + len(tags) - 1      # a tag with a space counts with its quotation marks
        if size > place.tags_max.value:
            r.add("TAGS_TOO_LONG", REFUSED, f"the tags have {size} letters together; the limit is {place.tags_max.value}")
    count = sum(x.count("#") for x in re.findall(r"(?<!\w)(?:#\w+)+", text or ""))        # "#a#b" are two
    if place.hashtags_max and count > place.hashtags_max.value:
        r.add("TOO_MANY_HASHTAGS", REFUSED, f"{count} hashtags; the limit is {place.hashtags_max.value}")
    names = len(re.findall(r"(?<![\w.])@\w", text or ""))
    if place.mentions_max and names > place.mentions_max.value:
        r.add("TOO_MANY_NAMES", REFUSED, f"{names} names with @; the limit is {place.mentions_max.value}")
    missing = [c for c in about.get("credits") or [] if c.strip() and c.strip() not in (text or "")]
    if missing:
        r.add("CREDITS_MISSING", REFUSED, f"{len(missing)} credit line(s) that the licences demand are not in the {place.text_name}: {missing[0][:120]}")


def _about(about: Mapping) -> dict:
    """The texts in the expected types. One credit line may be given as plain text."""
    out = dict(about)
    if isinstance(out.get("credits"), str):
        out["credits"] = [out["credits"]]
    for k in ("title", "text"):
        if not isinstance(out.get(k), (str, type(None))):
            raise ValueError(f"{k} must be text")
    for k in ("tags", "credits"):
        if out.get(k) is not None and not (isinstance(out[k], (list, tuple)) and all(isinstance(x, str) for x in out[k])):
            raise ValueError(f"{k} must be a list of texts")
    return out


def check_delivery(file, platform: str, about: Mapping | None = None, *, prober: media.Prober | None = None, played: Played | None = None,
                   runner=None) -> FileReport:
    """`about`: {"title", "text", "tags", "credits"}; None = the texts are not written yet, which is said. The file is played through once;
    give `played` (from `play`) when it is checked for several places."""
    about = None if about is None else _about(about)
    place, path = PLATFORMS[platform], Path(file)
    r = FileReport(path.name, "video", {"platform": platform})
    try:
        r.facts["bytes"] = path.stat().st_size
    except OSError:
        r.add("NOT_READABLE", REFUSED, "the file was not found")
        return r
    p = (prober or media.Prober.detect()).probe(path)
    if p["status"] == "unavailable":
        r.add("NOT_CHECKED", UNKNOWN, "ffprobe is missing, so the file was not looked at", "install FFmpeg")
    elif p["status"] != "ok":
        r.add("DAMAGED", REFUSED, "not a readable video file")
    else:
        info = media.parse_ffprobe(p["data"], "video")
        _file(r, path, place, info)
        add_played(r, played or play(path, runner=runner), bool(info["audio"]), "render it again")
    if about is None:
        r.add("TEXTS_NOT_CHECKED", LOOK, "title and description were not given, so they were not checked")
    else:
        _texts(r, place, about)
    return r
