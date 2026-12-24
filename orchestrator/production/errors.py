"""How a stage stops. Two kinds only, so the runner never has to guess what an exception means."""
from __future__ import annotations


class NeedsInput(Exception):
    """The pipeline cannot continue without something only a person (or a machine setup step) can supply.
    `how` is the exact next step."""

    def __init__(self, code: str, message: str, how: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.how = code, message, how


class StageFailed(Exception):
    """The stage ran and its result is not acceptable. `details` go into the run result."""

    def __init__(self, code: str, message: str, details=()):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.details = code, message, tuple(details)


class ConfigError(ValueError):
    pass
