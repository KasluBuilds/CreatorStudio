"""Local ffmpeg renderer for validated edit plans: review copies and offline output (T-REN-001).

Standard library plus the local ffmpeg/ffprobe. Implemented and tested on synthetic media; nothing here is VERIFIED.
See README.md.
"""
from .model import LoudnessTarget, Problem, RenderResult
from .render import render_plan

__all__ = ["render_plan", "RenderResult", "Problem", "LoudnessTarget"]
