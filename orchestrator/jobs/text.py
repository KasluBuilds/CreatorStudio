"""Text that leaves the project folder: no keys, no places on this computer, no spoken words."""
from __future__ import annotations

import re
from pathlib import Path

from creator_state.redact import redact_text

LIMIT = 400
# Every folder of an absolute path; the last name stays. Names may hold spaces, so the match is generous.
_WINDOWS = re.compile(r"""(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]+|\\\\[^\\/:*?"<>|\r\n]+\\+)(?:[^\\/:*?"<>|\r\n]+[\\/]+)*""")
_POSIX = re.compile(r"""(?<![\w.:/~<>)-])/[^/\s"'<>|:]+/(?:[^/"'<>|:\r\n]+/)*""")
_QUOTED = re.compile(r'".*"|[“”„«»].*[“”„«»]', re.S)
_HOME = re.compile(r"""(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]+Users|/home|/Users)[\\/]+[^\\/:*?"<>|\r\n\s]+(?![^\s:"'<>|]*[\\/])""", re.I)       # the name of a user at the end of a path


def places(text: str, project: Path) -> str:
    """Paths inside the project become relative to it, all others lose their folders."""
    for base in {str(project), project.as_posix(), str(project).replace("\\", "\\\\")}:
        text = re.sub(re.escape(base) + r"(?:[\\/]+|(?![\w.-]))", "", text, flags=re.I if ":" in base else 0)
    text = _HOME.sub("…", text)
    return _POSIX.sub("…/", _WINDOWS.sub("…/", text))


def clean(text, project: Path, *, words: bool = False, limit: int = LIMIT) -> str:
    """`words`: keep what stands in double quotes of any form (single ones are also apostrophes and stay). The pipeline quotes speech that way, and only a question may show it."""
    text = places(redact_text(str(text or "")), project)
    if not words:
        text = _QUOTED.sub('"(left out)"', text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"
