"""What can be preferred, and which setting of the editor or of the shorts it moves. Limits are narrower than the packages allow."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Aspect:
    key: str
    target: str                      # "editor" (editor.EditorConfig) | "shorts" (short_form.ShortsConfig)
    setting: str
    question: str                    # how to ask the creator
    default: Any                     # the package's own default; a test compares them
    step: float = 0.0                # 0 = on/off
    low: float = 0.0
    high: float = 0.0
    less: str = "off"                # the word for a smaller value of the setting
    more: str = "on"

    @property
    def switch(self) -> bool:
        return self.step == 0

    def clean(self, value: Any) -> Any:
        """The value itself, or ValueError when it is not one this aspect can have."""
        if self.switch:
            if not isinstance(value, bool):
                raise ValueError(f"{self.key} is on or off (true or false)")
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not self.low <= value <= self.high:
            raise ValueError(f"{self.key} must be a number from {self.low:g} to {self.high:g}")
        return round(value) if isinstance(self.default, int) else round(float(value), 3)

    def seen(self, value: Any) -> Any:
        """The value a judged video had. It may lie outside the limits: a short of 120 s can be "too long"."""
        if self.switch:
            return self.clean(value)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not -1000 <= value <= 100_000:
            raise ValueError(f"{self.key}: the value the video had must be a number")
        return round(float(value), 3)

    def limit(self, value: float) -> Any:
        return self.clean(min(self.high, max(self.low, round(value) if isinstance(self.default, int) else value)))


ASPECTS = {a.key: a for a in (
    Aspect("pauses", "editor", "kept_pause_s", "Were the pauses between sentences too short, too long or right?", 0.5, 0.15, 0.2, 0.9, "shorter", "longer"),
    Aspect("broll_gap", "editor", "broll_spacing_s", "Did pictures over your speech come too often, too rarely or right?", 6.0, 2.0, 2.0, 30.0, "more_often", "less_often"),
    Aspect("broll_length", "editor", "broll_max_s", "Did a picture over your speech stay too short, too long or right?", 6.0, 2.0, 2.0, 12.0, "shorter", "longer"),
    Aspect("music", "editor", "music", "Do you want music under your speech?", True),
    Aspect("music_level", "editor", "music_gain_db", "Was the music too quiet, too loud or right?", -26, 3, -40, -14, "quieter", "louder"),
    Aspect("titles", "editor", "titles", "Do you want section titles on the picture?", True),
    Aspect("captions", "editor", "captions", "Do you want captions in the long video?", False),
    Aspect("cold_open", "editor", "force_cold_open", "Should a strong moment be placed before the beginning?", False),
    Aspect("restarts", "editor", "cut_restarts", "Should unfinished sentences that you start again be cut?", True),
    Aspect("short_length", "shorts", "max_duration_s", "Were the shorts too short, too long or right?", 90.0, 15.0, 15.0, 90.0, "shorter", "longer"),
    Aspect("short_count", "shorts", "max_shorts", "Were there too few shorts, too many or right?", 5, 1, 1, 10, "fewer", "more"),
    Aspect("short_pauses", "shorts", "kept_pause_s", "Were the pauses in the shorts too short, too long or right?", 0.35, 0.1, 0.1, 0.6, "shorter", "longer"),
    Aspect("short_title", "shorts", "hook_title", "Do you want a title at the start of a short?", False),
    Aspect("short_captions", "shorts", "captions", "Do you want captions in the shorts?", True),
)}
