"""What a stage handler gets and gives back, and the seams where the outside world is plugged in."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from creator_state import util
from creator_state.project import Project

from .config import ProductionConfig


@dataclass
class Services:
    """External capabilities. The defaults are the real ones; tests and other hosts replace single entries."""
    transcriber: Any = None                     # a media_analysis TranscriptionProvider; None = built from the settings
    research_transport: Any = None              # None = the real https transport
    source_web: Callable[[], Any] | None = None         # factory of a source_reading.Web; None = the real network
    face_detector: Callable[[str], Any] | None = None   # model file -> detector; None = subject_detection.FaceDetector
    asset_providers: tuple = ()                 # empty = Wikimedia Commons when external_assets is on
    resolve_adapter: Callable[[], Any] | None = None    # factory; None = the live adapter


@dataclass(frozen=True)
class StageResult:
    outputs: tuple[str, ...] = ()
    summary: str = ""
    skipped: bool = False


@dataclass
class Context:
    project: Project
    cfg: ProductionConfig
    services: Services
    stage: str
    notes: list = field(default_factory=list)

    @property
    def dir(self) -> Path:
        return self.project.dir

    def path(self, rel: str) -> Path:
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write_json(self, rel: str, data: Any) -> str:
        util.atomic_write_text(self.path(rel), util.pretty_json(data))
        return rel

    def read_json(self, rel: str) -> Any:
        import json
        return json.loads((self.dir / rel).read_text(encoding="utf-8"))

    def op(self, op_id: str, what: str, fn: Callable[[], Any], describe: Callable[[Any], str] = lambda v: "done") -> Any:
        """Journal one repeatable step. The step itself decides what it can reuse; an earlier completion is not proof that its
        file still exists, so the work is always evaluated again."""
        verdict = self.project.begin_operation(self.stage, op_id, what)
        try:
            value = fn()
        except BaseException as exc:
            if verdict == "started":
                self.project.fail_operation(self.stage, op_id, f"{type(exc).__name__}: {exc}")
            raise
        if verdict == "started":
            self.project.complete_operation(self.stage, op_id, describe(value))
        return value

    def warn(self, text: str) -> None:
        self.notes.append(text)
        self.project.log.event("production.warning", text, "WARN", stage=self.stage)
