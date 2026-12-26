"""Per-project production settings: `Projects/<slug>/production.json`.

Everything here is a choice of the creator or operator. Unknown keys are refused, so a typo cannot silently turn a setting off.
Paths may be absolute; the file lives in the project folder, which is never committed.
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from creator_state import util

from .errors import ConfigError

FILE_NAME = "production.json"
BACKENDS = ("local", "resolve")


@dataclass(frozen=True)
class ProductionConfig:
    backend: str = "local"                      # "local" = ffmpeg render, no Resolve timeline; "resolve" = Resolve timeline
    language: str | None = None                 # spoken language ("hr", "en"); None lets the engine detect it
    speech_engines: tuple[str, ...] = ()        # engine files of outside engines (ENGINE_PROTOCOL.md), first choice first
    whisper_model: str | None = None            # path of a local ggml model file; used when no engine above can run
    transcripts: Mapping[str, str] = field(default_factory=dict)   # media file name -> SRT/VTT/JSON to import instead
    dialogue_sources: tuple[str, ...] = ()      # media file names that carry the story; empty = every video with sound
    width: int | None = None                    # long-form frame; None = the first dialogue video's size
    height: int | None = None
    captions: bool | None = None                # burn captions into the long-form video; None = the learned preference, else no
    shorts: bool = True
    people_model: str | None = None             # face detection model for framing the shorts (subject_detection/README.md); None = from movement
    central_idea: str | None = None             # the creator's own statement of what the video is about
    audience: str | None = None
    audience_promise: str | None = None
    judged_by: str | None = None                # "human:<name>" or "model:<name>"; required with the three above
    annotations: str | None = None              # JSON file: creative_director Annotation records
    research_topic: str | None = None           # None = no research
    research_questions: tuple[str, ...] = ()
    research_forms: tuple[str, ...] = ()        # other wordings to search as they are, e.g. the English or scientific name
    research_also: tuple[str, ...] = ()         # "news" (GDELT), "community" (Hacker News, leads only)
    research_search: str | None = None          # https address of your own SearXNG web search
    research_package: str | None = None         # folder of a finished research_package; its research is taken over, nothing is searched again
    outline: str | None = None                  # outline.json written before filming; compared with what was said
    references: str | None = None               # folder of reference_analysis records; their principles are written beside the plan
    preferences: str | None = None              # creator_preferences store: settings learned from earlier feedback (read only)
    dna_store: str | None = None                # Creator DNA store directory (read only)
    asset_library: str | None = None            # folder with the creator's own reusable media
    asset_attestations: str | None = None       # JSON file with human rights attestations
    external_assets: bool = False               # search Wikimedia Commons and download candidates into quarantine
    private_terms: tuple[str, ...] = ()         # names that must never appear in an outside asset search
    prices: str | None = None                   # price list for the cost estimate (costs/README.md)
    max_qc_rounds: int = 3                      # review renders at most, the first one included
    resolve_project: str | None = None          # backend "resolve": the Resolve project to build in
    resolve_create_project: bool = False        # create that project when it does not exist
    resolve_output_dir: str | None = None       # backend "resolve": folder Resolve may export to (not under Projects/)

    def __post_init__(self) -> None:
        if self.backend not in BACKENDS:
            raise ConfigError(f"backend must be one of {BACKENDS}, not {self.backend!r}")
        if (self.width is None) != (self.height is None):
            raise ConfigError("set both width and height, or neither")
        for n in ("width", "height"):
            v = getattr(self, n)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 16 <= v <= 16384 or v % 2):
                raise ConfigError(f"{n} must be an even number of pixels")
        if not isinstance(self.captions, (bool, type(None))):
            raise ConfigError("captions must be true, false or null")
        for n in ("shorts", "external_assets", "resolve_create_project"):
            if not isinstance(getattr(self, n), bool):
                raise ConfigError(f"{n} must be true or false")
        if isinstance(self.max_qc_rounds, bool) or not isinstance(self.max_qc_rounds, int) or not 1 <= self.max_qc_rounds <= 10:
            raise ConfigError("max_qc_rounds must be 1 to 10")
        if not isinstance(self.transcripts, Mapping) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in self.transcripts.items()):
            raise ConfigError("transcripts must map a media file name to a transcript file")
        for n in ("speech_engines", "dialogue_sources", "research_questions", "research_forms", "research_also", "private_terms"):
            v = getattr(self, n)
            if isinstance(v, str) or not all(isinstance(x, str) for x in v):
                raise ConfigError(f"{n} must be a list of texts")
            object.__setattr__(self, n, tuple(v))
        for f in dataclasses.fields(self):
            if f.type == "str | None" and not isinstance(getattr(self, f.name), (str, type(None))):
                raise ConfigError(f"{f.name} must be text or null")
        if self.backend == "resolve" and not (self.resolve_project and self.resolve_output_dir):
            raise ConfigError("backend 'resolve' needs resolve_project and resolve_output_dir")
        if (self.central_idea or self.audience or self.audience_promise) and not (
                self.judged_by or "").startswith(("human:", "model:")):
            raise ConfigError("central_idea, audience and audience_promise need judged_by ('human:<name>' or 'model:<name>')")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProductionConfig":
        if not isinstance(data, Mapping):
            raise ConfigError("production settings must be a JSON object")
        unknown = sorted(set(data) - {f.name for f in dataclasses.fields(cls)})
        if unknown:
            raise ConfigError(f"unknown setting(s): {', '.join(unknown)}")
        try:
            return cls(**data)
        except TypeError as exc:
            raise ConfigError(str(exc)) from exc

    def to_dict(self) -> dict:
        return {f.name: (list(v) if isinstance(v := getattr(self, f.name), tuple) else dict(v) if isinstance(v, Mapping) else v)
                for f in dataclasses.fields(self)}


def load(project_dir: Path) -> ProductionConfig:
    p = Path(project_dir) / FILE_NAME
    if not p.exists():
        return ProductionConfig()
    try:
        return ProductionConfig.from_dict(json.loads(p.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{FILE_NAME}: {exc}") from exc


def save(project_dir: Path, cfg: ProductionConfig) -> Path:
    p = Path(project_dir) / FILE_NAME
    util.atomic_write_text(p, util.pretty_json(cfg.to_dict()))
    return p
