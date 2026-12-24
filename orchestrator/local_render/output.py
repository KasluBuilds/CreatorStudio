"""Where a render may be written, and the atomic publish. Every check is made on resolved paths, so a symlink or
junction inside an allowed directory cannot lead out of it."""
from __future__ import annotations

import ntpath
import os
import re
import secrets
from pathlib import Path
from typing import Iterable

from edit_plan import paths as plan_paths
from edit_plan.fidelity import PROJECTS_SEQUENCE

from .model import RenderError

_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def check_target(out_path, roots: Iterable, sources: Iterable[str], overwrite: bool) -> Path:
    """The resolved target path, or a RenderError. Creates nothing."""
    if isinstance(roots, (str, bytes, os.PathLike)):
        raise RenderError("INVALID_ARGUMENT", "allowed_output_roots must be a list of directories")
    raw = Path(out_path)
    if not raw.is_absolute():
        raise RenderError("OUTPUT_PATH_INVALID", "the output path must be absolute")
    if raw.suffix.lower() != ".mp4" or _BAD_NAME.search(raw.name) or ntpath.isreserved(raw.name):
        raise RenderError("OUTPUT_PATH_INVALID", "the output must be a plain .mp4 file name")
    try:
        parent = raw.parent.resolve(strict=True)
    except (OSError, RuntimeError):
        raise RenderError("OUTPUT_DIR_MISSING", "the output directory does not exist") from None
    if not parent.is_dir():
        raise RenderError("OUTPUT_DIR_MISSING", "the output directory is not a directory")
    allowed = []
    for r in roots:
        try:
            if Path(r).is_absolute():
                allowed.append(Path(r).resolve(strict=True))
        except (OSError, RuntimeError):
            continue                         # a root that does not exist allows nothing
    if not any(parent.is_relative_to(r) for r in allowed):
        raise RenderError("OUTPUT_NOT_ALLOWED", "the output directory is not inside allowed_output_roots")
    parts = plan_paths.parts_of(str(parent))
    if parts is not None and plan_paths.contains_sequence(parts, PROJECTS_SEQUENCE):
        raise RenderError("OUTPUT_UNDER_PROJECTS", "outputs under CreatorStudio\\Projects are not approved")
    target = parent / raw.name
    for s in sources:
        src = Path(s).resolve()
        if src.parent == parent:
            raise RenderError("OUTPUT_BESIDE_SOURCE", "the output directory holds a source file of this plan")
        if target.exists() and src.exists() and target.samefile(src):
            raise RenderError("OUTPUT_IS_SOURCE", "the output is a source file of this plan")
    if os.path.lexists(target):
        if target.is_symlink() or not target.is_file():
            raise RenderError("OUTPUT_PATH_INVALID", "the output exists and is not a plain file")
        if not overwrite:
            raise RenderError("OUTPUT_EXISTS", "the output already exists and overwrite is off")
    return target


def partial_path(target: Path) -> Path:
    return target.with_name(f".{secrets.token_hex(6)}.partial.mp4")


def publish(partial: Path, target: Path, overwrite: bool) -> None:
    """Rename within one directory. Without `overwrite` a file that appeared meanwhile is never replaced."""
    try:
        if overwrite:
            os.replace(partial, target)
        elif os.name == "nt":
            os.rename(partial, target)       # fails on Windows when the target exists
        else:
            os.link(partial, target)
            os.unlink(partial)
    except FileExistsError:
        raise RenderError("OUTPUT_EXISTS", "the output appeared while rendering; it was not replaced") from None
    except OSError as exc:
        raise RenderError("PUBLISH_FAILED", f"the finished file could not be renamed ({type(exc).__name__})") from None
