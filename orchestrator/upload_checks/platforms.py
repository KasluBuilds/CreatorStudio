"""What each place accepts, as data with source and day. Shapes and lengths of shorts come from `short_form.platforms`."""
from __future__ import annotations

from dataclasses import dataclass

from short_form import platforms as S
from short_form.platforms import Limit

CHECKED = "2026-12-25"
_YT_SIZE = "https://support.google.com/youtube/answer/71673?hl=en"
_YT_ENC = "https://support.google.com/youtube/answer/1722171?hl=en"
_YT_API = "https://developers.google.com/youtube/v3/docs/videos"
_TT = "https://developers.tiktok.com/doc/content-posting-api-media-requirements"
_TT_POST = "https://developers.tiktok.com/doc/content-posting-api-reference-direct-post"
_IG = "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media"


def _l(value, source: str, note: str = "") -> Limit:
    return Limit(value, True, source, note, CHECKED)


@dataclass(frozen=True)
class Place:
    key: str
    name: str
    max_bytes: Limit
    max_duration_s: Limit
    min_duration_s: Limit | None
    containers: Limit               # brands of the mp4 family this check can see: "mp4", "mov", "webm"
    video_codecs: Limit
    audio_codecs: Limit | None
    max_audio_rate: Limit | None
    frame_rates: Limit | None
    max_bit_rate: Limit | None
    vertical: bool                  # True: must be upright (or square) to be shown as intended
    fast_start: Limit | None
    title_max: Limit | None
    text_max: Limit
    text_name: str
    tags_max: Limit | None = None       # total letters of all tags
    hashtags_max: Limit | None = None
    caution_over_s: Limit | None = None
    max_width: Limit | None = None
    sides: Limit | None = None              # (least, most) pixels for width and height
    max_channels: Limit | None = None
    only_420: Limit | None = None           # colour stored as 4:2:0
    mentions_max: Limit | None = None       # @names


YOUTUBE = Place("youtube", "YouTube", _l(256_000_000_000, _YT_SIZE), _l(12 * 3600.0, _YT_SIZE), None,
                _l(("mp4",), _YT_ENC, "recommended"), _l(("h264",), _YT_ENC, "recommended"), _l(("aac", "opus"), _YT_ENC, "recommended"),
                _l(48000, _YT_ENC, "recommended"), None, None, False, _l(True, _YT_ENC, "recommended"), _l(100, _YT_API), _l(5000, _YT_API),
                "description", _l(500, _YT_API), None, _l(900.0, _YT_SIZE, "longer than 15 minutes needs a verified account"))
SHORTS = Place("shorts", "YouTube Shorts", YOUTUBE.max_bytes, S.SHORTS.max_duration_s, None, YOUTUBE.containers, YOUTUBE.video_codecs,
               YOUTUBE.audio_codecs, YOUTUBE.max_audio_rate, None, None, True, YOUTUBE.fast_start, YOUTUBE.title_max, YOUTUBE.text_max,
               "description", YOUTUBE.tags_max, None, S.SHORTS.caution_over_s)
TIKTOK = Place("tiktok", "TikTok", _l(4_000_000_000, _TT), S.TIKTOK.max_duration_s, None, _l(("mp4", "mov", "webm"), _TT),
               _l(("h264", "hevc", "vp8", "vp9"), _TT), None, None, S.TIKTOK.frame_rate_range, None, True, None, None,
               _l(2200, _TT_POST, "counted in UTF-16 units"), "caption", None, None,
               _l(180.0, _TT, "some accounts may post only up to 3 minutes"), sides=_l((360, 4096), _TT))
REELS = Place("reels", "Instagram Reels", _l(300_000_000, _IG, "limit of the publishing API"), S.REELS.max_duration_s, S.REELS.min_duration_s,
              _l(("mp4", "mov"), _IG), _l(("h264", "hevc"), _IG), _l(("aac",), _IG), _l(48000, _IG), S.REELS.frame_rate_range,
              _l(25_000_000, _IG), True, _l(True, _IG), None, _l(2200, _IG), "caption", None, _l(30, _IG),
              max_width=_l(1920, _IG), max_channels=_l(2, _IG), only_420=_l(True, _IG), mentions_max=_l(20, _IG))
PLATFORMS = {p.key: p for p in (YOUTUBE, SHORTS, TIKTOK, REELS)}
