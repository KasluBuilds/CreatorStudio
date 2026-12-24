"""Timeline assembly: a validated edit plan -> a complete Resolve timeline, proven by readback (T-ASM-001, M-EDT-02).

Every change goes through `resolve_executor.Executor`. Exercised offline with `FakeResolve` only: NOT TESTED against a
live Resolve. See README.md.
"""
from .assembler import AssemblyResult, TimelineRenderResult, assemble, render_timeline
from .prepare import Prepared, Step, prepare
from .readback import READBACK_LIMITS, Difference
from .state import StateError, resolve_uncertain

__all__ = ["AssemblyResult", "Difference", "Prepared", "READBACK_LIMITS", "StateError", "Step",
           "TimelineRenderResult", "assemble", "prepare", "render_timeline", "resolve_uncertain"]
