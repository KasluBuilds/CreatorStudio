"""Quality control of a rendered file against its edit plan, and the bounded revision loop (T-QC-001).

Implemented and unit-tested; nothing here is VERIFIED. See README.md.
"""
from .correctors import CORRECTORS, Correction, propose
from .loop import LoopResult, Round, revision_loop
from .qc import CHECKS, run_qc
from .report import CheckRecord, Issue, QCReport, render_markdown
from .rules import HUMAN_REVIEW, RULES
from .samples import extract_frames
from .thresholds import QCThresholds

__all__ = ["CORRECTORS", "Correction", "propose", "LoopResult", "Round", "revision_loop", "CHECKS", "run_qc",
           "CheckRecord", "Issue", "QCReport", "render_markdown", "HUMAN_REVIEW", "RULES", "extract_frames",
           "QCThresholds"]
