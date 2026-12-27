"""Git process boundary shared by all Pages setup, comparison and write callers."""
from __future__ import annotations

import subprocess
from pathlib import Path

GIT_TIMEOUT_SECONDS = 120


class PagesPublishError(RuntimeError):
    """A Git operation needed for Pages publication could not proceed."""


def git_bytes(args: list[str], *, cwd: str) -> subprocess.CompletedProcess[bytes]:
    """Run a read-only command whose output is file content, not text."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=GIT_TIMEOUT_SECONDS)


def git(args: list[str], *, cwd: str) -> subprocess.CompletedProcess:
    """Validate the working directory independently of executable availability."""
    directory = Path(cwd)
    if not directory.exists():
        raise FileNotFoundError(f"working directory does not exist: {cwd}")
    if not directory.is_dir():
        raise NotADirectoryError(f"working directory is not a directory: {cwd}")
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                              text=True, timeout=GIT_TIMEOUT_SECONDS)
    except FileNotFoundError as exc:
        raise PagesPublishError("git er ikke installert") from exc
