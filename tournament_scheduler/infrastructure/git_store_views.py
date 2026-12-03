"""Read-only state and repository projections for the Git store adapter."""

from __future__ import annotations

import subprocess
from typing import Any, Mapping

from tournament_scheduler.season.state import canonical_state_revision



def projection(self, season: str, *, include: frozenset[str] | None = None) -> Mapping[str, Any]:
    """Return a read-only projection of the canonical state."""
    from tournament_scheduler.application.ports.common import PortError, PortErrorCode

    if not self.has_state(season):
        raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")

    snapshot = self._store.load(season)
    projection = {
        "season": season,
        "revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
        "fingerprint": str(snapshot.schedule.get("fingerprint") or ""),
        "layout": self._store.layout(season),
        "has_export_context": snapshot.export_context is not None,
    }

    if include is None or "schedule" in include:
        projection["schedule"] = snapshot.schedule
    if include is None or "decisions" in include:
        projection["decisions"] = snapshot.decisions
    if include is None or "export_context" in include:
        projection["export_context"] = snapshot.export_context

    return projection




def _git_status(self) -> dict[str, Any]:
    """Get Git repository status."""
    try:
        # Check if we're in a Git repo
        subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            cwd=self.root,
            capture_output=True,
            check=True,
        )
        # Get current branch
        branch_result = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        branch = branch_result.stdout.strip()
        # Get HEAD commit
        head_result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        head = head_result.stdout.strip()
        # Check if dirty
        status_result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        dirty = bool(status_result.stdout.strip())
        return {
            "is_git_repo": True,
            "branch": branch,
            "head": head,
            "dirty": dirty,
        }
    except Exception:
        return {"is_git_repo": False}
