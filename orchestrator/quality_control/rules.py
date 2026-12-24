"""The one table of issue codes: severity, category, what was expected, what to do, and which corrector may do it.

Severity rule: blocker = the file or plan must not be delivered (broken, wrong format, lost picture or sound, rights,
changed originals, words nobody said); major = a viewer will notice and the edit needs work; minor = below the
comfortable default but usable; subjective = a matter of taste (only for issues added by a reviewer; no deterministic
check here produces it). Blockers and majors fail a report, minor and subjective issues do not.
"""
from __future__ import annotations

from dataclasses import dataclass

SEVERITIES = ("blocker", "major", "minor", "subjective")
FAILING = ("blocker", "major")


@dataclass(frozen=True)
class Rule:
    severity: str
    category: str
    expected: str
    correction: str
    corrector: str | None = None       # name in correctors.CORRECTORS; None = a person or another tool must act


_FILE, _PIC, _SND, _CAP, _PLAN, _RIGHTS = "render_file", "picture", "sound", "captions", "edit", "rights"

RULES: dict[str, Rule] = {
    # the rendered file
    "FILE_MISSING": Rule("blocker", _FILE, "a non-empty rendered file", "render again and read the renderer's problems"),
    "FILE_UNREADABLE": Rule("blocker", _FILE, "a file ffprobe can read", "render again"),
    "CONTAINER_WRONG": Rule("blocker", _FILE, "the container the plan exports", "render with the planned format"),
    "VIDEO_CODEC_WRONG": Rule("blocker", _FILE, "the video codec the plan exports", "render with the planned codec"),
    "AUDIO_CODEC_UNEXPECTED": Rule("minor", _FILE, "a common audio codec", "render the audio as AAC"),
    "PIXEL_FORMAT_UNSUPPORTED": Rule("major", _FILE, "a pixel format ordinary players decode", "render as yuv420p"),
    "FRAME_SIZE_WRONG": Rule("blocker", _FILE, "the timeline's frame size", "render at the planned size"),
    "ASPECT_WRONG": Rule("blocker", _FILE, "the timeline's aspect ratio",
                         "render at a size with the planned aspect ratio"),
    "FRAME_RATE_WRONG": Rule("blocker", _FILE, "exactly the timeline's frame rate", "render at the timeline rate"),
    "FRAME_RATE_VARIABLE": Rule("major", _FILE, "a constant frame rate", "render with a constant frame rate"),
    "FRAME_COUNT_WRONG": Rule("blocker", _FILE, "as many decoded frames as the plan has", "render again in full"),
    "DECODE_ERRORS": Rule("blocker", _FILE, "the whole file decodes without an error", "render again"),
    "VIDEO_STREAM_MISSING": Rule("blocker", _FILE, "a video stream", "render again with video enabled"),
    "AUDIO_STREAM_MISSING": Rule("blocker", _FILE, "an audio stream", "render again with audio enabled"),
    "AUDIO_UNEXPECTED": Rule("minor", _FILE, "no sound, the plan has none", "find out where the sound comes from"),
    "AV_LENGTH_DIFFERENCE": Rule("major", _FILE, "sound and picture of the planned length", "render again"),
    "AV_START_OFFSET": Rule("major", _FILE, "sound and picture start together", "render again"),
    # picture and sound over time
    "BLACK_UNPLANNED": Rule("blocker", _PIC, "the planned footage is visible",
                            "check this segment's source range, track and transform, then render again"),
    "FROZEN_UNPLANNED": Rule("major", _PIC, "the planned footage moves",
                             "check this segment's source range, then render again"),
    "PICTURE_NOT_AS_PLANNED": Rule("blocker", _PIC, "the planned source range is shown",
                                   "check this segment's source, range, track and order, then render again"),
    "PICTURE_IN_GAP": Rule("blocker", _PIC, "a black frame, the plan has no footage here", "render the plan again"),
    "TEXT_NOT_VISIBLE": Rule("blocker", _CAP, "the planned caption or title is visible", "render again with the text"),
    "SOUND_NOT_AS_PLANNED": Rule("blocker", _SND, "the planned source range is heard",
                                 "check this segment's source, range, audio track and order, then render again"),
    "SOUND_IN_GAP": Rule("blocker", _SND, "silence, the plan has no sound here", "render the plan again"),
    "SOUND_SHIFTED": Rule("major", _SND, "sound at its planned time", "correct the offset, then render again"),
    "SILENCE_IN_DIALOGUE": Rule("blocker", _SND, "the recorded speech is heard",
                                "check this segment's audio track and gain, then render again"),
    "SILENCE_UNPLANNED": Rule("major", _SND, "the planned sound is heard",
                              "check this segment's audio track and gain, then render again"),
    "CHANNEL_SILENT": Rule("major", _SND, "sound in every channel", "check the channel mapping of the sources"),
    "AUDIO_CLIPPING": Rule("major", _SND, "peaks below full scale", "lower the gain of these segments",
                           "lower_gain"),
    "AUDIO_CLIPPED_ORIGINAL": Rule("minor", _SND, "a recording without clipping",
                                   "none by editing: the recording itself is clipped"),
    "TRUE_PEAK_HIGH": Rule("minor", _SND, "true peaks below the limit", "lower the overall level slightly"),
    "LOUDNESS_LOW": Rule("minor", _SND, "integrated loudness in the default range", "raise the overall level"),
    "LOUDNESS_HIGH": Rule("minor", _SND, "integrated loudness in the default range", "lower the overall level"),
    "LOUDNESS_RANGE_WIDE": Rule("minor", _SND, "a loudness range that works on a phone", "level the segments"),
    "MUSIC_LOUDER_THAN_SPEECH": Rule("major", _SND, "speech clearly above the music", "lower the music", "lower_gain"),
    "MUSIC_CLOSE_TO_SPEECH": Rule("minor", _SND, "speech clearly above the music", "lower the music", "lower_gain"),
    # the plan
    "PLAN_INVALID": Rule("blocker", _PLAN, "a plan without validation errors", "correct the plan"),
    "SHORT_GAP": Rule("major", _PLAN, "no hole of a few frames in a base track", "move the later items up",
                      "close_short_gap"),
    "SHOT_FLASH": Rule("major", _PLAN, "no shot of only a few frames", "lengthen or remove the shot"),
    "SHOT_SHORT": Rule("minor", _PLAN, "shots long enough to be read", "lengthen or remove the shot"),
    "SENTENCE_START_REMOVED": Rule("major", _PLAN, "sentences start with their first word",
                                   "move the segment's start back to the start of the sentence"),
    "SENTENCE_END_REMOVED": Rule("major", _PLAN, "sentences are finished",
                                 "move the segment's end to the end of the sentence"),
    "SENTENCE_INNER_CUT": Rule("minor", _PLAN, "nothing inside a sentence is removed",
                               "listen to the join and confirm that the meaning is unchanged"),
    # captions
    "CAPTION_NOT_QUOTED": Rule("blocker", _CAP, "captions quote the transcript word for word",
                               "take the caption text from the transcript"),
    "CAPTION_NOT_HEARD": Rule("major", _CAP, "captions only for words that are in the edit",
                              "remove the caption or bring its words back"),
    "CAPTION_OUT_OF_SYNC": Rule("major", _CAP, "the caption is on screen while its words are heard",
                                "move the caption to its words"),
    "CAPTION_SYNC_LOOSE": Rule("minor", _CAP, "the caption starts and ends close to its words",
                               "move the caption's start or end to its words"),
    "CAPTION_FLASH": Rule("major", _CAP, "captions stay long enough to be noticed", "show it longer", "extend_caption"),
    "CAPTION_SHORT": Rule("minor", _CAP, "the comfortable minimum time on screen", "show it longer", "extend_caption"),
    "CAPTION_LONG": Rule("minor", _CAP, "at most the maximum time on screen", "split the caption"),
    "CAPTION_UNREADABLE": Rule("major", _CAP, "at most the maximum reading speed", "show it longer or split it",
                               "extend_caption"),
    "CAPTION_FAST": Rule("minor", _CAP, "a comfortable reading speed", "show it longer or split it", "extend_caption"),
    "CAPTION_LINE_LONG": Rule("minor", _CAP, "lines within the maximum length", "break the line or split the caption"),
    "CAPTION_TOO_MANY_LINES": Rule("minor", _CAP, "at most the maximum number of lines", "split the caption"),
    "CAPTION_OVERLAP": Rule("major", _CAP, "one caption at a time", "end the earlier caption when the next one starts",
                            "trim_caption_overlap"),
    "TEXT_OUTSIDE_FRAME": Rule("major", _CAP, "the whole text is visible", "shorten or split the text"),
    # minor because the text box is estimated and the platforms' margins are guidance
    "TEXT_OUTSIDE_SAFE_AREA": Rule("minor", _CAP, "the text inside the safe area", "shorten or split the text"),
    # rights and originals
    "RIGHTS_NOT_CLEARED": Rule("blocker", _RIGHTS, "every source that is not the creator's own is cleared",
                               "clear the asset in the manifest or remove it"),
    "ORIGINAL_CHANGED": Rule("blocker", _RIGHTS, "originals identical to what was planned from",
                             "stop and find out what changed the original; never overwrite it"),
    "ORIGINAL_MISSING": Rule("blocker", _RIGHTS, "every source file is present", "restore the original at its path"),
}

# QUALITY_CONTROL.md asks for these too, but no deterministic check can decide them. They are listed in every report.
HUMAN_REVIEW: tuple[str, ...] = (
    "The opening makes a truthful promise.",
    "The story is coherent and understandable.",
    "No sentence that is needed for the context was left out as a whole.",
    "Jokes and reactions keep their timing.",
    "Meaningful pauses are kept and the remaining ones feel right.",
    "B-roll supports the point being made.",
    "Graphics do not contradict the narration.",
    "Speech is intelligible and nothing masks it (only the average level of music against speech is measured).",
    "A short has its own context and payoff.",
    "The creator's personality is intact.",
    "No essential content is cropped and important subjects are inside the safe area.",
    "Lips and sound are in sync (only the start and length of the streams are measured).",
    "Every frame is the planned one: only 3 to 5 frames of each shot are compared with the original, at a coarse size, so a "
    "short wrong insert, or another moment of a shot that hardly changes, is not noticed in the picture.",
    "The words are the planned words: the sound is compared by its level over time, not understood. Speech lost under "
    "music, or replaced by speech with the same rhythm, is not noticed.",
    "Text on screen says what was planned (only that something is drawn at its place is measured).",
    "The rights stated in the plan are true (only that they are stated is checked).",
)
