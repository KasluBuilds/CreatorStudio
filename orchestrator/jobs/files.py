"""Reading beside a running production without disturbing it.

On Windows an open file cannot be replaced by another process, also not when the reader shares it for deletion (measured: most writes
failed). A viewer that opened `project_state.json` at the wrong moment would make the pipeline's own write fail. So the viewer opens it only
while it holds the project's state lock, for which a writer waits (`creator_state.util.FileLock`, 10 s). The system removes that lock file when
the viewer closes it or dies. Everything else is read in one go and only when it changed."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path

from creator_state.project import Project

STATE_LOCK_WAIT_S = 1.0
STATE_LOCK_STALE_S = 120.0       # `FileLock` takes a lock this old for the remains of a crash; then nobody is writing


class StateBusy(OSError):
    """The state was being written all the time; nothing was opened."""


def _open(path: Path):
    if os.name != "nt":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 0x7, None, 3, 0x80, None)        # GENERIC_READ; share read, write and delete; OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


class Reader:
    """Remembers what it read, so that a repeated snapshot opens only files that changed."""

    def __init__(self) -> None:
        self._seen: dict[tuple, tuple] = {}

    def read(self, path: Path, last: int | None = None) -> bytes:
        """The whole file, or its last `last` bytes. Raises OSError."""
        for left in (2, 1, 0):
            try:
                st = os.stat(path)
                key, stamp = (str(path), last), (st.st_mtime_ns, st.st_size)
                if self._seen.get(key, (None,))[0] == stamp:
                    return self._seen[key][1]
                with _open(path) as f:
                    if last is not None and st.st_size > last:
                        f.seek(-last, os.SEEK_END)
                    data = f.read()
                self._seen[key] = (stamp, data)
                return data
            except PermissionError:         # it is being replaced this very moment
                if not left:
                    raise
                time.sleep(0.05)
        raise AssertionError

    def read_state(self, project: Path) -> bytes:
        """The recorded state. Raises OSError; StateBusy when it could not be opened without being in the way of a writer."""
        path = project / "project_state.json"
        if os.name != "nt":
            return self.read(path)              # an open file can be replaced there
        st = os.stat(path)
        old = self._seen.get((str(path), None))
        if old and old[0] == (st.st_mtime_ns, st.st_size):
            return old[1]
        lock = _hold(project / Project.LOCK_FILE)
        if lock is None:
            if _left_behind(project / Project.LOCK_FILE):
                return self.read(path)          # its writer crashed long ago
            if old:
                return old[1]                   # what was true a moment ago
            raise StateBusy("the state is being written")
        try:
            return self.read(path)
        finally:
            os.close(lock)


def _left_behind(lock: Path) -> bool:
    try:
        return time.time() - os.stat(lock).st_mtime > STATE_LOCK_STALE_S
    except OSError:
        return False


def _hold(path: Path) -> int | None:
    """The state lock, taken the way `FileLock` takes it, or None when a writer keeps it. A lock that a crash left behind is not removed here."""
    end = time.monotonic() + STATE_LOCK_WAIT_S
    while True:
        try:
            return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY)       # O_TEMPORARY: gone when it is closed
        except (FileExistsError, PermissionError):
            if time.monotonic() >= end:
                return None
            time.sleep(0.01)


def _process_start(pid: int) -> float | bool:
    """Start time of a process (seconds since 1970), True if it exists but its start is unknown, False if there is none."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5         # access denied: somebody's process, so it exists
        try:
            code, times = wintypes.DWORD(), [wintypes.FILETIME() for _ in range(4)]
            if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:       # not STILL_ACTIVE
                return False
            if not k.GetProcessTimes(h, *map(ctypes.byref, times)):
                return True
            return ((times[0].dwHighDateTime << 32) + times[0].dwLowDateTime) / 1e7 - 11644473600
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except (OSError, OverflowError):
        return False
    try:
        ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = next(int(x.split()[1]) for x in Path("/proc/stat").read_text().splitlines() if x.startswith("btime"))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return True


def run_lock(path: Path, reader: Reader) -> dict | None:
    """Who the run lock names (production/lock.py): {"alive": bool, "since": time, "why": text}, or None without one. The file alone
    proves nothing: a crash leaves it behind, and its process number may meanwhile belong to another program. The lock itself belongs
    to the operating system and is not tried here, because trying it could turn away a run that is just starting."""
    try:
        made = os.stat(path).st_mtime
        text = reader.read(path).decode("ascii", "replace")
    except FileNotFoundError:
        return None
    except OSError as exc:
        return {"alive": False, "since": None, "why": f"the run lock cannot be read ({type(exc).__name__})"}
    since = datetime.fromtimestamp(made, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not text and time.time() - made >= 10:       # a run that ended properly empties the file before it removes it
        return None
    number = text.partition("pid=")[2].split(" ")[0].strip()
    if not number.isdigit() or not 0 < int(number) < 2**32:
        fresh = not text                            # the file exists for a moment before its content does
        return {"alive": fresh, "since": since, "why": "" if fresh else "the run lock names no process"}
    start = _process_start(int(number))
    if start is False:
        return {"alive": False, "since": since, "why": "the program that made the run lock is gone"}
    if start is not True and start > made + 3:
        return {"alive": False, "since": since, "why": "the program that made the run lock is gone (its process number belongs to a newer program)"}
    return {"alive": True, "since": since, "why": ""}
