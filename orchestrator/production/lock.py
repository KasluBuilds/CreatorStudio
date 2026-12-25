"""One run per project. The operating system holds the lock for the process and gives it back when the process ends, however it ends,
so nobody has to delete a file after a crash. The file itself only says who holds it; left behind by a crash it means nothing."""
from __future__ import annotations

import os
import time
from pathlib import Path

from creator_state import util

_AT = 1 << 20           # the locked byte lies far behind the text, so that others can still read it


class AlreadyRunning(Exception):
    pass


class LockUnavailable(Exception):
    """The lock file cannot be opened: no permission in the project folder, or the file is write-protected."""


def _open(path: Path) -> int:
    """On Windows opening is refused for a moment while another run removes the file."""
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4, None):
        try:
            return os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0))
        except PermissionError as exc:
            if wait is None:
                raise LockUnavailable(f"{path.name} cannot be written in the project folder: {exc.strerror}") from exc
            time.sleep(wait)


def _take(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, _AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class RunLock:
    """`crashed` is True when an earlier run left its file behind."""

    def __init__(self, path: Path):
        self.path, self.crashed, self._fd = Path(path), False, None

    def __enter__(self) -> "RunLock":
        while True:
            left = self.path.exists()
            fd = _open(self.path)
            if not _take(fd):
                os.close(fd)
                raise AlreadyRunning(str(self.path.name))
            try:
                same = os.name == "nt" or os.path.samestat(os.fstat(fd), os.stat(self.path))
            except FileNotFoundError:
                same = False
            if same:
                break
            os.close(fd)                    # the holder before us removed the file between our open and our lock
        self.crashed = left and os.fstat(fd).st_size > 0
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"pid={os.getpid()} at={util.utcnow()}\n".encode())
        self._fd = fd
        return self

    def __exit__(self, *exc) -> bool:
        if os.name != "nt":
            self.path.unlink(missing_ok=True)
        os.ftruncate(self._fd, 0)
        os.close(self._fd)                  # gives the lock back
        if os.name == "nt":
            try:
                self.path.unlink(missing_ok=True)
            except OSError:                 # the next run has it open already
                pass
        return False
