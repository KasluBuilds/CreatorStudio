"""Short-form derivation: independent vertical edit plans from a story brief (T-SFE-001). See README.md."""
from .derive import derive_shorts
from .model import PlatformVariant, Reason, Rejected, Short, ShortsConfig, ShortsResult
from .platforms import DEFAULT_PLATFORMS, REELS, SHORTS, TIKTOK, Insets, Limit, PlatformProfile

__all__ = ["derive_shorts", "ShortsConfig", "ShortsResult", "Short", "Rejected", "Reason", "PlatformVariant",
           "DEFAULT_PLATFORMS", "TIKTOK", "REELS", "SHORTS", "Insets", "Limit", "PlatformProfile"]
