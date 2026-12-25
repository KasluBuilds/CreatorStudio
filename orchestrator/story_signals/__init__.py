"""story_signals: which lines of a recording may matter, with the words that say so. Word rules and counting; it understands nothing."""
from .analyse import analyse
from .model import VERSION, Evidence, SegmentSignals, SignalsError, StorySignals
from .report import suggest_marks, to_markdown

__all__ = ["Evidence", "SegmentSignals", "SignalsError", "StorySignals", "VERSION", "analyse", "suggest_marks", "to_markdown"]
