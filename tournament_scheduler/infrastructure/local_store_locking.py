"""Stable local writer leases survive canonical directory swaps.

Local operations use this lease for their aggregate plus auxiliary metadata;
the canonical swap/recovery lock remains owned by canonical_season_store.

Trust assumption: the lock file's parent directory (the store data root) is a
trusted, private directory that callers do not expose to symlink substitution.
``acquire_fd`` validates the opened descriptor's identity so a symlink or a
swapped entry cannot relocate the lease outside that trusted directory.
"""
from __future__ import annotations

import errno
import importlib
import os
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from .local_store_support import LocalStoreLockError, _lock_path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
# Loaded by name: type stubs only describe its contents when checked on Windows.
msvcrt: Any = importlib.import_module("msvcrt") if os.name == "nt" else None


def acquire_fd(path: Path, timeout: float) -> int | None:
    if fcntl is None and msvcrt is None:
        raise PortError(PortErrorCode.UNAVAILABLE, "No supported process lock implementation")
    path.parent.mkdir(parents=True, exist_ok=True)
    open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    # O_NONBLOCK (where available) keeps opening a FIFO or other special file
    # from blocking before fstat can validate it. On platforms with O_NOFOLLOW
    # the kernel rejects a symlink at open time; on platforms without it we
    # pre-check is_symlink() before opening (a residual TOCTOU race remains),
    # then fall back to the post-open fstat regular-file check.
    if not hasattr(os, "O_NOFOLLOW") and path.is_symlink():  # pragma: no cover - no-O_NOFOLLOW platforms
        raise PortError(PortErrorCode.UNAVAILABLE, "Lock cannot be a symlink")
    try:
        fd = os.open(path, open_flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PortError(PortErrorCode.UNAVAILABLE, "Lock cannot be a symlink") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PortError(PortErrorCode.UNAVAILABLE, "Lock is not a regular file")
        # Validate descriptor identity: confirm the opened entry still matches
        # the path, catching entry substitution after open on platforms without
        # O_NOFOLLOW (a residual TOCTOU race there). The fd itself remains the
        # authoritative lease regardless of later path mutations.
        try:
            path_stat = os.stat(path)
        except OSError:
            pass  # entry removed after open: the fd still holds the lease
        else:
            if path_stat.st_ino != st.st_ino or path_stat.st_dev != st.st_dev:
                raise PortError(PortErrorCode.UNAVAILABLE, "Lock entry identity changed after open")
        start = time.monotonic()
        while True:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:  # pragma: no cover - Windows
                    # Windows allows locking a byte range beyond EOF, so an
                    # empty lock file still acquires a 1-byte lease at offset 0.
                    # No pre-lock write: the file may stay empty and callers'
                    # position-0 metadata is never touched by the lock.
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
