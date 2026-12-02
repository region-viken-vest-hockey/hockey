"""Stable local writer leases survive canonical directory swaps.

Local operations use this lease for their aggregate plus auxiliary metadata;
the canonical swap/recovery lock remains owned by canonical_season_store.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from .local_store_support import LocalStoreLockError, _lock_path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None


def acquire_fd(path: Path, timeout: float) -> int | None:
    if fcntl is None and msvcrt is None:
        raise PortError(PortErrorCode.UNAVAILABLE, "No supported process lock implementation")
    if path.is_symlink():
        raise PortError(PortErrorCode.UNAVAILABLE, "Lock cannot be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if msvcrt is not None:  # pragma: no cover - Windows
            os.write(fd, b"\0")
        start = time.monotonic()
        while True:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:  # pragma: no cover - Windows
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return fd
            except (BlockingIOError, PermissionError):
                if time.monotonic() - start >= timeout:
                    os.close(fd)
                    return None
                time.sleep(0.01)
    except BaseException:
        os.close(fd)
        raise


def release_fd(fd: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:  # pragma: no cover - Windows
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


@contextmanager
def _season_write_lock(config, season: str, *, timeout: float = 30.0):
    fd = acquire_fd(_lock_path(config, season), timeout)
    if fd is None:
        raise LocalStoreLockError(f"Could not acquire writer lock for season {season}")
    try:
        yield
    finally:
        release_fd(fd)


@contextmanager
def _season_read_lock(config, season: str):
    # Serialize local metadata reads as well. The canonical aggregate reader
    # independently uses its own swap/recovery lock; neither lock lives inside
    # the season directory that is renamed by a write.
    with _season_write_lock(config, season, timeout=config.lock_timeout):
        yield
