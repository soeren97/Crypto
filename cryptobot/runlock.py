"""One cryptobot process at a time.

Each process keeps the trading state in memory and writes it back after every order
and cycle. Two processes at once (a `run` loop plus a scheduled `run --once`, or two
scheduled runs when a cycle is slow) would each miss the other's orders in flight
and could place the same order twice, and the last one to save would undo the
other's bookkeeping. The same goes for `resume` while the loop is running: the
loop's next save would silently put the halt back.

The lock is an operating-system file lock on state/run.lock, so it disappears when
the process ends, however it ends: there is never a stale lock to clean up.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

# Windows locks block reads of the locked bytes, so lock one byte well past the
# holder's line; other processes can still read who holds it.
_LOCK_OFFSET = 1 << 16


class AlreadyRunning(RuntimeError):
    """Another cryptobot process holds the lock. The message says which, if known."""


class RunLock:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._fh = None

    def holder(self) -> str:
        try:
            text = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        return text or "unknown process"

    def acquire(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")  # never truncate before holding the lock: it would erase the holder's line
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(_LOCK_OFFSET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise AlreadyRunning(self.holder()) from None
        fh.seek(0)
        fh.truncate()
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        fh.write(f"pid {os.getpid()} since {stamp}\n".encode("utf-8"))
        fh.flush()
        self._fh = fh
        return self

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(_LOCK_OFFSET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass  # closing the file releases it anyway
        finally:
            fh.close()

    def __enter__(self) -> "RunLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()
