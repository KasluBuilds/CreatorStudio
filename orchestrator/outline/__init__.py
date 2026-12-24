"""outline: what a recording should cover, before it is filmed. Questions, facts with sources, things to show. Never dialogue."""
from .build import build_outline, compare_with_transcript, facts_from, to_markdown
from .model import NOTICE, PURPOSES, Fact, Finding, Outline, OutlineError, Section, check, reads_like_a_line

__all__ = ["Fact", "Finding", "NOTICE", "Outline", "OutlineError", "PURPOSES", "Section", "build_outline", "check", "compare_with_transcript",
           "facts_from", "reads_like_a_line", "to_markdown"]
