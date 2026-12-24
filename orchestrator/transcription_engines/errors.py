"""One coded error type, so a caller can react to the reason and not to the wording."""
from __future__ import annotations

from media_analysis.models import MediaAnalysisError


class EngineError(MediaAnalysisError):
    """`code` is stable; the message is for people. A MediaAnalysisError, so existing callers already handle it."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
