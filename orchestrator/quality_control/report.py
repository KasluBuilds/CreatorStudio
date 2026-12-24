"""Report data: issues (fields of QUALITY_CONTROL.md section 5), check records, the report, and its Markdown form."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from .rules import FAILING, RULES, SEVERITIES

STATUSES = ("passed", "failed", "not_run", "not_applicable")
VERDICTS = ("pass", "fail", "incomplete")


@dataclass(frozen=True)
class Issue:
    issue_id: str
    severity: str
    frame_range: tuple[int, int] | None      # timeline frames, half-open, 0 = first frame; None = the whole file
    category: str
    evidence: str                            # what was observed
    expected: str
    proposed_correction: str
    confidence: float                        # 0-1, a judgement of the method, not a calibrated probability
    auto_correction_safe: bool               # True only when a corrector produced a concrete, permitted change
    code: str
    check_id: str
    timecode: str | None = None              # position in the file, for a person
    segment_ids: tuple[str, ...] = ()
    caption_ids: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)   # numbers a corrector needs


@dataclass(frozen=True)
class CheckRecord:
    check_id: str
    description: str
    status: str
    required: bool
    reason: str | None = None                # why it did not run or does not apply
    measured: dict[str, Any] = field(default_factory=dict)
    issue_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class QCReport:
    verdict: str
    issues: tuple[Issue, ...]
    checks: tuple[CheckRecord, ...]
    profile: str
    render_path: str | None
    render_sha256: str | None
    plan_hash: str | None
    human_review: tuple[str, ...] = ()       # not decided here, by design
    expectations: tuple[dict[str, Any], ...] = ()       # the plan's own expectations and what decided each
    thresholds: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self), allow_nan=False))

    def by_severity(self, severity: str) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if i.severity == severity)

    def codes(self) -> list[str]:
        return [i.code for i in self.issues]

    def check(self, check_id: str) -> CheckRecord:
        return next(c for c in self.checks if c.check_id == check_id)

    @property
    def not_run_required(self) -> tuple[CheckRecord, ...]:
        return tuple(c for c in self.checks if c.required and c.status == "not_run")


def make_issue(code: str, check_id: str, evidence: str, *, frames: tuple[int, int] | None = None,
               timecode: str | None = None, segments: tuple[str, ...] = (), captions: tuple[str, ...] = (),
               confidence: float = 1.0, data: dict[str, Any] | None = None) -> Issue:
    """The id depends on what is wrong and where, so the same defect keeps its id in the next round."""
    rule = RULES[code]
    where = json.dumps([code, frames, segments, captions, evidence if frames is None and not captions else ""])
    return Issue(f"{code.lower().replace('_', '-')}-{hashlib.sha256(where.encode()).hexdigest()[:8]}", rule.severity,
                 frames, rule.category, evidence, rule.expected, rule.correction, confidence, False, code, check_id,
                 timecode, tuple(segments), tuple(captions), dict(data or {}))


def verdict_of(issues: tuple[Issue, ...], checks: tuple[CheckRecord, ...]) -> str:
    if any(i.severity in FAILING for i in issues):
        return "fail"
    if any(c.required and c.status == "not_run" for c in checks):
        return "incomplete"
    return "pass"


def _clean(text: Any) -> str:
    """One line without Markdown or HTML control characters: evidence may quote file names and transcripts."""
    out = " ".join(str(text).split())
    for ch in "\\`*_[]<>|#":
        out = out.replace(ch, "\\" + ch)
    return out


def render_markdown(report: QCReport) -> str:
    """For a person: the verdict, the worst issues first, then what was not checked."""
    headline = {"pass": "PASS", "fail": "FAIL", "incomplete": "INCOMPLETE (a required check did not run)"}
    lines = [f"# Quality control: {headline[report.verdict]}", "",
             f"Profile: {report.profile}. File: {_clean(report.render_path or 'none')}.",
             "Issues: " + ", ".join(f"{len(report.by_severity(s))} {s}" for s in SEVERITIES) + "."]
    for severity in SEVERITIES:
        found = report.by_severity(severity)
        if found:
            lines += ["", f"## {severity.capitalize()} ({len(found)})"]
        for i in sorted(found, key=lambda x: (x.frame_range or (-1, -1), x.code)):
            where = i.timecode or "whole file"
            if i.frame_range:
                where += f", frames {i.frame_range[0]} to {i.frame_range[1] - 1}"
            items = ", ".join(i.segment_ids + i.caption_ids)
            lines += ["", f"- **{i.code}** at {where}" + (f" ({_clean(items)})" if items else ""),
                      f"  - Observed: {_clean(i.evidence)}", f"  - Expected: {_clean(i.expected)}",
                      f"  - Correction: {_clean(i.proposed_correction)}"
                      + (" (can be applied automatically)" if i.auto_correction_safe else ""),
                      f"  - Confidence: {i.confidence:.2f}, id {i.issue_id}"]
    lines += ["", "## Not checked"]
    not_run = [c for c in report.checks if c.status == "not_run"]
    lines += [f"- {c.description}{' (required)' if c.required else ''}: {_clean(c.reason)}" for c in not_run]
    if not not_run:
        lines.append("- Every automatic check that applies ran.")
    lines += ["", "## For a person to judge"] + [
        f"- Stated in the plan ({_clean(e['qc_id'])}): {_clean(e['description'] or 'no description')}"
        for e in report.expectations if e["status"] == "needs_person"] + [f"- {h}" for h in report.human_review]
    lines += ["", "## Checks", "", "| Check | Result | Note |", "|---|---|---|"]
    lines += [f"| {c.description} | {c.status.replace('_', ' ')} | {_clean(c.reason or '')} |" for c in report.checks]
    return "\n".join(lines) + "\n"
