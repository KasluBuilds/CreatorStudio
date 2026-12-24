"""Running external programs: argument list, no shell, always a timeout, and replaceable in tests."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Sequence

from .errors import EngineError


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    peak_memory_bytes: int | None = None      # None = the platform did not tell


Runner = Callable[[Sequence[str], float], RunResult]


def _peak_memory(process: subprocess.Popen) -> int | None:
    """Peak working set of a finished child. Windows keeps it readable while we hold the process handle."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                           "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    query = ctypes.WinDLL("kernel32").K32GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    ok = query(int(process._handle), ctypes.byref(counters), counters.cb)
    return int(counters.PeakWorkingSetSize) if ok else None


def default_runner(argv: Sequence[str], timeout_s: float) -> RunResult:
    try:
        process = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, shell=False)
    except OSError as exc:
        raise EngineError("FFMPEG_NOT_STARTED", f"cannot start {os.path.basename(argv[0])}: {exc.strerror}") from exc
    with process:
        try:
            out, err = process.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.communicate()
            raise EngineError("ENGINE_TIMEOUT", f"no result within {timeout_s:g} s; the process was stopped") from exc
        except BaseException:
            process.kill()
            raise
        return RunResult(process.returncode, out, err, _peak_memory(process))
