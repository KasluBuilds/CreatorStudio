"""Editor Agent's deterministic core (T-EDT-003): story brief + transcript + measurements + cleared assets -> edit plan.

Offline, standard library only, runs no external program and opens no media. See README.md.
"""
from .build import build_edit
from .model import AssetNeed, EditorConfig, EditorResult, Record

__all__ = ["AssetNeed", "EditorConfig", "EditorResult", "Record", "build_edit"]
