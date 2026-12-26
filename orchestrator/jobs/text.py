"""Text that leaves the project folder: no keys, no places on this computer, no spoken words."""
from __future__ import annotations

import re
from pathlib import Path

from creator_state.redact import redact_text

LIMIT = 400
# Every folder of an absolute path; the last name stays, unless it is the name of a user. Names may hold spaces, so the match is generous.
_IN_NAME = r"""(?:(?![A-Za-z]:[\\/])[^\\/:*?"'<>|\s])"""              # a drive letter begins the next path of a list
_LAST = rf"""({_IN_NAME}+(?:[ ](?=[A-ZÀ-ÖØ-ÞČĆŽŠĐŁŚŹŻŐŰĞİŞ]){_IN_NAME}+)*)?"""
_WINDOWS = re.compile(r"""(?<![A-Za-z0-9])((?:[A-Za-z]:[\\/]+|\\\\[^\\/:*?"<>|\r\n]+\\+)(?:[^\\/:*?"<>|\r\n]+[\\/]+)*)""" + _LAST)
_POSIX = re.compile(r"""(?<![\w.:/~<>)-])(/[^/\s"'<>|:]+/(?:[^/"'<>|:\r\n]+/)*)""" + _LAST)
_USERS = re.compile(r"(?:.*[\\/])?(?:Users|home)[\\/]+", re.I)
_QUOTED = re.compile(r'["“”„«»].*["“”„«»]|[“„«»].*', re.S)          # to the last sign of any form; after one that never ends, everything


def _cut(m: re.Match) -> str:
    return "…" if m[2] and _USERS.fullmatch(m[1]) else "…/" + (m[2] or "")


def places(text: str, project: Path) -> str:
    """Paths inside the project become relative to it, all others lose their folders."""
    for base in {str(project), project.as_posix(), str(project).replace("\\", "\\\\")}:
        text = re.sub(re.escape(base) + r"(?:[\\/]+|(?![\w.-]))", "", text, flags=re.I if ":" in base else 0)
    return _WINDOWS.sub(_cut, _POSIX.sub(_cut, text))              # in this order, so that a shortened path is not taken for a new one


def clean(text, project: Path, *, words: bool = False, limit: int = LIMIT) -> str:
    """`words`: keep what stands in double quotes of any form (single ones are also apostrophes and stay). The pipeline quotes speech that way, and only a question may show it."""
    text = places(redact_text(str(text or "")), project)
    if not words:
        text = _QUOTED.sub('"(left out)"', text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"
