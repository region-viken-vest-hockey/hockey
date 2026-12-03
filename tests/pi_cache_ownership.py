"""Git-evidenced classification of the one external Pi package cache.

The ownership guard, not the harness, decides whether a path is repository-owned.
Only the exact cache directory can qualify; ignore status never exempts other
Pi resources, and tracked/index/HEAD uncertainty always refuses the exemption.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


_GIT_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10).stdout


def external_pi_git_cache_is_runtime(root: Path) -> bool:
    """Prove ignored, untracked cache status against a stable real index/HEAD.

    HEAD ownership is checked too: a staged index deletion must not launder
    repository-owned implementation into an external runtime installation.
    """
    cache = root / ".pi/git"
    if not cache.is_dir() or cache.is_symlink() or cache.parent.is_symlink():
        return False
    if any(os.environ.get(name) for name in _GIT_OVERRIDES):
        return False
    try:
        top = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel")).strip())
        if top.resolve() != root.resolve():
            return False
        index = Path(os.fsdecode(_git(root, "rev-parse", "--git-path", "index")).strip())
        if not index.is_absolute():
            index = root / index
        index_lock = index.with_name(index.name + ".lock")
        if index.is_symlink() or index_lock.exists() or index_lock.is_symlink():
            return False
        before = index.read_bytes()
        head = _git(root, "rev-parse", "--verify", "HEAD")
        if _git(root, "ls-files", "--cached", "-z", "--", ".pi/git"):
            return False
        if _git(root, "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", ".pi/git"):
            return False
        # --no-index prevents tracked paths being mistaken for a negative
        # ignore query; the independent index/HEAD checks above reject those.
        _git(root, "check-ignore", "--quiet", "--no-index", "--", ".pi/git/")
        return (not index_lock.exists() and not index_lock.is_symlink() and index.read_bytes() == before
                and _git(root, "rev-parse", "--verify", "HEAD") == head)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
