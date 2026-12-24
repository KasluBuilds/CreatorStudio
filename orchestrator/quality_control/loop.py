"""The bounded revision loop: render, check, correct what is safe, render again.

Every correction starts from the best plan so far. A round that does not make the report better is discarded together
with its corrections, and no correction is ever applied twice. Whatever is left is returned as unresolved.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import partial
from typing import Any, Callable, Mapping

from edit_plan import EditPlan, plan_hash

from .correctors import Correction, Corrector, propose
from .qc import file_sha256, run_qc
from .report import Issue, QCReport

STOP_REASONS = ("passed", "no_safe_correction", "no_improvement", "max_rounds", "checks_incomplete")
Score = tuple[int, int, int, int]


@dataclass(frozen=True)
class Round:
    number: int                              # 1 = the plan as given
    plan_hash: str
    render_path: str | None
    render_error: str | None                 # the renderer's own message when it failed
    corrections: tuple[Correction, ...]      # what was changed for this round, compared with the best plan before it
    score: Score
    improved: bool | None                    # None for the first round
    report: QCReport

    def to_dict(self) -> dict[str, Any]:
        return {"number": self.number, "plan_hash": self.plan_hash, "render_path": self.render_path,
                "render_error": self.render_error, "corrections": [c.to_dict() for c in self.corrections],
                "score": list(self.score), "improved": self.improved, "report": self.report.to_dict()}


@dataclass(frozen=True)
class LoopResult:
    plan: EditPlan                           # the best plan that was rendered and checked
    report: QCReport                         # its report
    rounds: tuple[Round, ...]
    stopped_because: str
    render_is_current: bool                  # the file at the report's path is still the one it describes (sha256)

    @property
    def unresolved(self) -> tuple[Issue, ...]:
        return self.report.issues

    def to_dict(self) -> dict[str, Any]:
        return {"plan": self.plan.to_dict(), "report": self.report.to_dict(),
                "rounds": [r.to_dict() for r in self.rounds], "stopped_because": self.stopped_because,
                "render_is_current": self.render_is_current, "unresolved": [i.issue_id for i in self.unresolved]}


def _score(report: QCReport) -> Score:
    """Smaller is better. Checks that did not run come first: fewer issues because less was checked is no progress."""
    return (len(report.not_run_required), *(len(report.by_severity(s)) for s in ("blocker", "major", "minor")))


def _corrections(plan: EditPlan, report: QCReport, backend: str, correctors: Mapping[str, Corrector] | None,
                 tried: set[str]) -> tuple[EditPlan, tuple[Correction, ...]]:
    """One coherent set: worst issues first, no item changed twice, nothing that was tried before."""
    chosen: list[Correction] = []
    touched: set[str] = set()
    order = {s: n for n, s in enumerate(("blocker", "major", "minor", "subjective"))}
    for issue in sorted(report.issues, key=lambda i: order[i.severity]):
        # re-proposed on the current plan, because an earlier correction in this set may have moved things
        c = propose(plan, issue, backend, correctors) if issue.auto_correction_safe else None
        if c is None or c.fingerprint in tried or c.items & touched:
            continue
        plan = c.plan
        chosen.append(c)
        touched |= c.items
    return plan, tuple(chosen)


def revision_loop(plan: EditPlan, render: Callable[[EditPlan, int], str | os.PathLike], *,
                  qc: Callable[..., QCReport] = run_qc, correctors: Mapping[str, Corrector] | None = None,
                  max_rounds: int = 3, backend: str = "local") -> LoopResult:
    """`render(plan, round_no)` returns the path of the rendered file and raises on failure; give every round its own
    path. `qc(plan, path)` checks it (use functools.partial for a transcript or a profile). `max_rounds` counts
    renders, the first one included, so nothing is returned that was not rendered and checked.
    """
    if type(max_rounds) is not int or max_rounds < 1:
        raise ValueError("max_rounds must be an int >= 1")
    if qc is run_qc:
        qc = partial(run_qc, backend=backend)
    rounds: list[Round] = []
    tried: set[str] = set()
    best: Round | None = None
    best_plan, candidate, applied = plan, plan, ()
    while True:
        path = error = None
        try:
            path = os.fspath(render(candidate, len(rounds) + 1))
        except Exception as exc:  # noqa: BLE001 - a failed render is a result of this round: recorded and judged below
            error = f"{type(exc).__name__}: {exc}"
        report = qc(candidate, path)
        score = _score(report)
        improved = None if best is None else score < best.score
        rounds.append(Round(len(rounds) + 1, plan_hash(candidate), path, error, applied, score, improved, report))
        if improved is not False:
            best, best_plan = rounds[-1], candidate
        if best.report.verdict == "pass":
            stopped = "passed"
            break
        candidate, applied = _corrections(best_plan, best.report, backend, correctors, tried)
        if not applied:
            stopped = ("no_improvement" if improved is False else
                       "checks_incomplete" if best.report.verdict == "incomplete" else "no_safe_correction")
            break
        if len(rounds) >= max_rounds:
            stopped = "max_rounds"
            break
        tried |= {c.fingerprint for c in applied}
    # read back, not inferred from the paths: a render that failed halfway may have overwritten the file as well
    current = best.report.render_sha256 is not None and file_sha256(best.render_path) == best.report.render_sha256
    return LoopResult(best_plan, best.report, tuple(rounds), stopped, current)
