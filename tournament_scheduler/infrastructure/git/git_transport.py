"""Git transport operations for GitHub Pages publishing."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class GitTransportError(Exception):
    """Git transport operation failed."""
    pass


@dataclass
class GitWorktreeOptions:
    """Options for git worktree operations."""
    branch: str = "gh-pages"
    repo_path: Path | None = None


class GitTransport:
    """Handles git operations for publishing to GitHub Pages."""

    def __init__(self, repo_path: Path | None = None) -> None:
        self._repo_path = repo_path or Path.cwd()

    def _run_git(self, args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
        """Run a git command and return the result."""
        return subprocess.run(
            ["git"] + args,
            cwd=cwd or self._repo_path,
            capture_output=True,
            text=True,
            check=False,
        )

    def is_git_repo(self, path: Path | None = None) -> bool:
        """Check if path is a git repository."""
        target = path or self._repo_path
        return (target / ".git").exists()

    def create_worktree(self, worktree_path: Path, branch: str, *, force_new_branch: bool = False) -> None:
        """Create a git worktree for the given branch."""
        args = ["worktree", "add"]
        if force_new_branch:
            args.extend(["-B", branch])
        args.extend([str(worktree_path), branch])

        result = self._run_git(args)
        if result.returncode != 0:
            # If branch already exists, try without -B
            if force_new_branch:
                args_no_force = ["worktree", "add", str(worktree_path), branch]
                result = self._run_git(args_no_force)
                if result.returncode != 0:
                    raise GitTransportError(f"Failed to create worktree for {branch}: {result.stderr}")
            else:
                raise GitTransportError(f"Failed to create worktree for {branch}: {result.stderr}")

    def remove_worktree(self, worktree_path: Path, force: bool = True) -> None:
        """Remove a git worktree."""
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(worktree_path))

        result = self._run_git(args)
        # Worktree removal failure is non-fatal
        if result.returncode != 0:
            pass  # Ignore cleanup failures

    def add_all(self, worktree_path: Path) -> None:
        """Stage all changes in worktree."""
        result = self._run_git(["add", "-A"], worktree_path)
        if result.returncode != 0:
            raise GitTransportError(f"Failed to stage changes: {result.stderr}")

    def commit(self, worktree_path: Path, message: str) -> bool:
        """Commit staged changes. Returns True if commit was created."""
        result = self._run_git(["commit", "-m", message], worktree_path)
        if result.returncode != 0:
            if "nothing to commit" in result.stdout.lower():
                return False
            raise GitTransportError(f"Failed to commit: {result.stderr}")
        return True

    def push(self, worktree_path: Path, branch: str, remote: str = "origin") -> None:
        """Push branch to remote."""
        result = self._run_git(["push", remote, branch], worktree_path)
        if result.returncode != 0:
            raise GitTransportError(f"Failed to push to {remote}/{branch}: {result.stderr}")

    def get_current_branch(self, path: Path | None = None) -> str:
        """Get the current branch name."""
        result = self._run_git(["branch", "--show-current"], path or self._repo_path)
        return result.stdout.strip()

    def get_commit_hash(self, path: Path | None = None) -> str:
        """Get the current commit hash."""
        result = self._run_git(["rev-parse", "HEAD"], path or self._repo_path)
        if result.returncode != 0:
            raise GitTransportError(f"Failed to get commit hash: {result.stderr}")
        return result.stdout.strip()