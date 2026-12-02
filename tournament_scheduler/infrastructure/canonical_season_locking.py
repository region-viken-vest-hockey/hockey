"""Native canonical swap/recovery lock and its observational availability probe.

Only this owner knows the native lock path. Probing never grants a lease or a
mutation capability; a writer may begin immediately after a successful probe.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - native Windows best-effort behavior
    fcntl = None


def season_lock_path(season_directory: Path) -> Path:
    return season_directory.parent / f".{season_directory.name}.lock"


def writer_available(season_directory: Path) -> bool:
    """Observe the actual native lock; unsupported locking is unverifiable."""
    if fcntl is None:
        return False
    path = season_lock_path(season_directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


@contextmanager
def season_directory_lock(season_directory: Path) -> Iterator[None]:
    """Serialize the writer's directory swap against read-time crash recovery.

    The swap temporarily renames the active season directory away before
    installing the staged tree, so for a brief window the active directory is
    absent while the last durable state sits at ``backup``. A concurrent reader
    must not mistake that in-progress window for an interrupted swap and restore
    the backup underneath the active writer. Both the writer's swap and a
    reader's recovery take this exclusive advisory lock, so recovery waits for
    the writer to finish (then observes a present active directory), while a
    genuinely crashed writer has already released the lock for the next reader.

    The lock is advisory and per-season. It is a no-op where ``fcntl`` is
    unavailable (Windows), matching the prior best-effort behavior there.
    """

    if fcntl is None:  # pragma: no cover - Windows fallback
        yield
        return
    parent = season_directory.parent
    parent.mkdir(parents=True, exist_ok=True)
    lock_path = season_lock_path(season_directory)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
