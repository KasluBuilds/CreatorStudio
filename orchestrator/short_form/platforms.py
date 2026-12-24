"""Platform limits as DATA. Every value says where it comes from, when that was read, and whether an official page
confirms it. The code never contains a platform number of its own: change a limit here (or pass other profiles in
`ShortsConfig.platforms`) and nothing else has to change.

Platforms change these pages without notice. `checked` is the day the page was read, not a promise about today.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CHECKED = "2026-12-24"
IMPLEMENTER = "implementer default"

_TT_API = "https://developers.tiktok.com/doc/content-posting-api-media-requirements"
_TT_ADS = "https://ads.tiktok.com/help/article/tiktok-auction-in-feed-ads?lang=en"
_IG_API = "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media"
_IG_ADS = "https://www.facebook.com/business/ads-guide/update/video/instagram-reels"
_YT_HELP = "https://support.google.com/youtube/answer/15424877?hl=en"
_YT_ADS = "https://support.google.com/google-ads/answer/9128498?hl=en"


@dataclass(frozen=True)
class Limit:
    """One value with its evidence. `confirmed` is True only if the official page at `source` states the value."""
    value: Any
    confirmed: bool
    source: str
    note: str = ""
    checked: str = CHECKED


@dataclass(frozen=True)
class Insets:
    """Pixels of the profile's own frame size that the platform's controls may cover."""
    top: int
    right: int
    bottom: int
    left: int


@dataclass(frozen=True)
class PlatformProfile:
    key: str                    # used in file names and export ids
    name: str
    size: Limit                 # (width, height)
    min_duration_s: Limit
    max_duration_s: Limit
    frame_rate_range: Limit     # (lowest, highest), or None = not known, not checked
    safe_insets: Limit          # Insets
    caution_over_s: Limit | None = None     # longer than this is allowed, but `note` must be read


_SIZE_NOTE = "9:16 is the recommended shape; the exact pixel size is our choice"
_ADS_NOTE = "published for ADS; the controls over an ordinary post are not documented and may differ"

TIKTOK = PlatformProfile(
    "tiktok", "TikTok",
    size=Limit((1080, 1920), False, IMPLEMENTER, _SIZE_NOTE + " (the API takes 360 to 4096 px per side)"),
    min_duration_s=Limit(3.0, False, IMPLEMENTER, "no official minimum found"),
    max_duration_s=Limit(600.0, True, _TT_API, "limit of the posting API; other upload routes may allow more"),
    frame_rate_range=Limit((23, 60), True, _TT_API),
    safe_insets=Limit(Insets(top=240, right=300, bottom=660, left=120), True, _TT_ADS,
                      "read from the picture in the page's 'In-Feed Standard' safe-zone download (720x1280: top 160, "
                      "sides 80, bottom 440, 120 more on the right in the lower 720 px), scaled by 1.5. The right value "
                      "is the lower-area one, where captions are. " + _ADS_NOTE))

REELS = PlatformProfile(
    "reels", "Instagram Reels",
    size=Limit((1080, 1920), False, IMPLEMENTER, _SIZE_NOTE + " (the API takes up to 1920 px width)"),
    min_duration_s=Limit(3.0, True, _IG_API),
    max_duration_s=Limit(900.0, True, _IG_API, "limit of the publishing API; the app may differ"),
    frame_rate_range=Limit((23, 60), True, _IG_API),
    safe_insets=Limit(Insets(top=269, right=65, bottom=672, left=65), True, _IG_ADS,
                      "14% top, 35% bottom, 6% each side, rounded up to pixels of 1080x1920. " + _ADS_NOTE))

SHORTS = PlatformProfile(
    "shorts", "YouTube Shorts",
    size=Limit((1080, 1920), False, IMPLEMENTER, _SIZE_NOTE + " (square is also accepted as a Short)"),
    min_duration_s=Limit(3.0, False, IMPLEMENTER, "no official minimum found"),
    max_duration_s=Limit(180.0, True, _YT_HELP),
    frame_rate_range=Limit(None, False, "", "no official range found"),
    safe_insets=Limit(Insets(top=288, right=192, bottom=672, left=48), True, _YT_ADS,
                      "read from the 1080x1920 safe-zone picture on the page. " + _ADS_NOTE),
    caution_over_s=Limit(60.0, True, _YT_HELP, "a Short over one minute with an active copyright claim of any type is "
                                               "blocked worldwide"))

DEFAULT_PLATFORMS = (TIKTOK, REELS, SHORTS)
