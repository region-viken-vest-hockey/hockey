"""Cooperative destination locks, automatically released on process death.

The lock inode is persistent: unlinking it would let waiters lock different
inodes for the same target. Parent directories must be operator-controlled.
"""
from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path


@contextmanager
def _lock(target: Path):
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError(f"symlink in destination path: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.parent / f".{target.name}.bundle-lock"
    if lock.is_symlink():
        raise ValueError(f"symlink in destination lock path: {lock}")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            if os.name == "nt":
                import msvcrt
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"0")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            raise ValueError(f"destination busy (another bundle install holds {lock.name})") from None
        yield
    finally:
        os.close(fd)


@contextmanager
def locks(targets: list[Path]):
    with ExitStack() as stack:
        for target in sorted({str(t): t for t in targets}.values(), key=str):
            stack.enter_context(_lock(target))
        yield
