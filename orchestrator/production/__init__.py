"""Runs a video project through every stage, from catalogued footage to a checked long-form file and shorts.

See README.md and AI_Creator_Studio_Documentation/PRODUCTION_PIPELINE.md.
"""
from .config import ProductionConfig
from .context import Services
from .errors import ConfigError, NeedsInput, StageFailed
from .runner import RunResult, run

__all__ = ["ConfigError", "NeedsInput", "ProductionConfig", "RunResult", "Services", "StageFailed", "run"]
