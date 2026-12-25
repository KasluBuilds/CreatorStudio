"""Every number the checks compare against, in one place.

All of them are IMPLEMENTER DEFAULTS: the user has not chosen targets (question Q14, loudness and quality targets, is
OPEN). They are data, so a decision changes a value here or in the caller, never the code of a check. `describe()`
returns each value with that label so a report can show what it was judged against.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any

BASIS = "implementer default (Q14 is OPEN)"


def _d(value: Any, why: str) -> Any:
    return field(default=value, metadata={"basis": BASIS, "why": why})


@dataclass(frozen=True)
class QCThresholds:
    # picture
    black_picture_ratio: float = _d(0.98, "share of dark pixels that makes a frame black")
    black_pixel_level: float = _d(0.10, "luminance (0-1) below which a pixel is dark")
    black_min_frames: int = _d(1, "one black frame at a cut is already a visible flash")
    freeze_noise: float = _d(0.001, "mean difference (0-1) below which two frames are the same picture")
    freeze_original_noise: float = _d(0.004, "same for the original at 64x36: what stays below this is noise or a "
                                             "movement a review copy may lose")
    freeze_min_s: float = _d(1.0, "shorter stops happen in normal footage")
    flash_shot_frames: int = _d(3, "a shot this short is seen as a glitch")
    short_shot_s: float = _d(0.4, "a shot this short can hardly be read")
    # sound
    silence_dbfs: float = _d(-60.0, "below this a finished mix has no sound at all")
    silence_min_s: float = _d(0.3, "a word fits in this; shorter silences are normal between words")
    original_sound_margin_db: float = _d(6.0, "the original counts as sounding this far above the silence level")
    original_sound_min_s: float = _d(0.1, "shorter sounds in a silent original are clicks or border rounding")
    clip_dbfs: float = _d(-0.5, "a clipped mix decodes to about this level after AAC encoding")
    true_peak_max_dbtp: float = _d(-1.0, "room for the platform's own re-encoding")
    loudness_min_lufs: float = _d(-20.0, "quieter than this sounds weak next to other videos")
    loudness_max_lufs: float = _d(-12.0, "louder than this is usually over-compressed or turned down")
    loudness_range_max_lu: float = _d(20.0, "a larger range is hard to follow on a phone")
    music_below_speech_db: float = _d(6.0, "music closer than this to the speech level competes with it")
    pause_below_speech_db: float = _d(15.0, "a removed piece this much quieter than the speech is a pause, not words")
    # streams
    av_length_tolerance_s: float = _d(0.1, "above codec padding, below a visible difference")
    av_start_tolerance_s: float = _d(0.045, "about the sync error people start to notice")
    # plan
    accidental_gap_max_frames: int = _d(5, "a hole this short in a base track is a mistake, a longer one a choice")
    sentence_cut_tolerance_s: float = _d(0.25, "transcript boundaries are not more exact than this")
    # captions
    caption_target_cps: float = _d(17.0, "comfortable reading speed, characters per second")
    caption_max_cps: float = _d(25.0, "above this most people cannot finish reading")
    caption_spoken_max_cps: float = _d(35.0, "a caption may be this fast where the person talks that fast; above it the times are wrong")
    caption_min_s: float = _d(0.8, "comfortable minimum time on screen")
    caption_flash_s: float = _d(0.4, "below this a caption is only a flash")
    caption_max_s: float = _d(7.0, "longer captions look stuck")
    caption_line_chars_wide: int = _d(42, "longest line on a 16:9 frame, where the renderer does not break lines")
    caption_line_chars_tall: int = _d(32, "longest line on a 9:16 frame, where the renderer does not break lines")
    caption_max_lines_wide: int = _d(2, "more lines cover the picture")
    caption_max_lines_tall: int = _d(3, "lines are short on a 9:16 frame")
    caption_lead_max_s: float = _d(0.5, "a caption this far ahead of its words gives them away")
    caption_linger_max_s: float = _d(1.5, "a caption may stay a moment after its words, not longer")
    caption_overlap_fix_max_frames: int = _d(6, "a longer overlap is not a rounding error; a person decides")
    # estimated text box: the plan has no text geometry, so it is computed from the edit_plan placement defaults
    title_size: float = _d(0.08, "title letter height as a share of the shorter side, as local_render draws it")
    text_char_width_em: float = _d(0.56, "average width of a bold sans-serif letter")
    text_line_height_em: float = _d(1.15, "line distance")
    text_wrap_margin: float = _d(0.07, "side margin at which local_render breaks lines")
    # safe areas as shares of the frame: (left and right, top, bottom)
    safe_margins_wide: tuple[float, float, float] = _d((0.05, 0.05, 0.05), "title-safe area of a 16:9 frame")
    safe_margins_tall: tuple[float, float, float] = _d(
        (0.06, 0.14, 0.35), "platform controls on a 9:16 frame (the values edit_plan places vertical captions by)")
    # file
    pixel_formats: tuple[str, ...] = _d(("yuv420p", "yuvj420p", "yuv420p10le"), "what ordinary players decode")
    audio_codecs: tuple[str, ...] = _d(("aac", "pcm_s16le", "pcm_s24le"), "what the two renderers write")

    def describe(self) -> dict[str, dict[str, Any]]:
        return {f.name: {"value": list(v) if isinstance(v := getattr(self, f.name), tuple) else v,
                         "basis": BASIS if v == f.default else "set by the caller", "why": f.metadata["why"]}
                for f in fields(self)}
