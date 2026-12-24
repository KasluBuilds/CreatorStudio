"""Still frames of a render for a later visual review: the middle of every shot and the place of every issue."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from edit_plan import EditPlan, validate_plan

from .media import SAFE_INPUT, Runner, run_tool
from .plan_map import PlanMap
from .report import QCReport


def extract_frames(plan: EditPlan, render_path: str | os.PathLike, out_dir: str | os.PathLike, *,
                   report: QCReport | None = None, max_frames: int = 40, width: int = 480,
                   runner: Runner | None = None, timeout_s: float = 60) -> list[dict[str, Any]]:
    """Write `qc-f<frame>.png` files into `out_dir`. Issue positions come first when there are more than `max_frames`.

    Returns one entry per wanted frame: {"frame", "timecode", "reasons", "path", "problem"}; `path` is None and
    `problem` says why when a frame could not be written. Raises ToolError only when ffmpeg itself is unusable.
    """
    m = PlanMap(plan, validate_plan(plan, backend="local").total_duration_frames)
    folder = Path(out_dir).resolve()
    if any(Path(s.path).resolve().parent == folder for s in plan.sources):
        raise ValueError("out_dir holds an original; choose another directory")
    wanted: dict[int, list[str]] = {}
    for i in report.issues if report else ():
        if i.frame_range:
            wanted.setdefault(min(sum(i.frame_range) // 2, m.total - 1), []).append(f"{i.code} {i.issue_id}")
    for a, b, span in m.shots():
        wanted.setdefault((a + b) // 2, []).append(f"middle of {span.segment.segment_id}")
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for frame in sorted(list(wanted)[:max_frames]):
        target = folder / f"qc-f{frame:07d}.png"
        target.unlink(missing_ok=True)                     # an old picture must not stand in for a failed one
        seek = max(0.0, (frame - 0.25) / float(m.rate))    # just before the frame, so rounding cannot skip it
        proc = run_tool("ffmpeg", ["-hide_banner", "-nostdin", "-v", "error", *SAFE_INPUT, "-ss", f"{seek:.6f}", "-i",
                                   os.path.abspath(render_path), "-frames:v", "1", "-vf", f"scale={int(width)}:-2",
                                   "-update", "1", str(target)], runner=runner, timeout=timeout_s)
        ok = proc.returncode == 0 and target.is_file() and target.stat().st_size > 0
        out.append({"frame": frame, "timecode": m.timecode(frame), "reasons": wanted[frame],
                    "path": str(target) if ok else None,
                    "problem": None if ok else " ".join((proc.stderr or "no picture at this frame").split())[:200]})
    return out
