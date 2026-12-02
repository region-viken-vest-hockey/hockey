"""Git and durable revision-history lookup for the Git store adapter."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot,
)
from tournament_scheduler.infrastructure.canonical_revision_history import (
    load_canonical_schedule_at_revision,
    revision_snapshot_path,
)



def list_revisions(self, season: str) -> list[str]:
    """List all recorded revisions for season, newest first."""
    # Check durable snapshots first
    rev_dir = revision_snapshot_path(season, "", season_root=self.root).parent
    revisions = []
    if rev_dir.exists():
        for path in rev_dir.glob("*.json"):
            try:
                rev = path.stem
                # Verify it's a valid revision by loading
                schedule = load_canonical_schedule_at_revision(season, rev, season_root=self.root)
                if schedule is not None:
                    revisions.append(rev)
            except Exception:
                continue
    # Also check Git history for schedule.json
    try:
        git_revisions = self._git_revision_list(season)
        for rev in git_revisions:
            if rev not in revisions:
                revisions.append(rev)
    except Exception:
        pass
    return revisions


def _git_revision_list(self, season: str) -> list[str]:
    """Get revisions from Git history."""
    season_file = (self.root / season / "schedule.json").resolve()
    try:
        repo_root = self._git_repo_root()
        rel_path = season_file.relative_to(repo_root).as_posix()
    except (ValueError, subprocess.CalledProcessError):
        return []

    try:
        result = subprocess.run(
            ["git", "rev-list", "HEAD", "--", rel_path],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        commits = result.stdout.strip().splitlines()
        revisions = []
        for commit in commits:
            commit = commit.strip()
            if not commit:
                continue
            blob_result = subprocess.run(
                ["git", "show", f"{commit}:{rel_path}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            if blob_result.returncode == 0:
                try:
                    import json
                    payload = json.loads(blob_result.stdout)
                    rev = payload.get("revision") or payload.get("canonical_state_revision")
                    if rev and rev not in revisions:
                        revisions.append(rev)
                except json.JSONDecodeError:
                    continue
        return revisions
    except Exception:
        return []


def _git_repo_root(self) -> Path:
    """Find the Git repository root."""
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=self.root,
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(result.stdout.strip())


def load_at_revision(self, season: str, revision: str) -> CanonicalSeasonSnapshot | None:
    """Load canonical state at a specific revision."""
    from tournament_scheduler.infrastructure.canonical_revision_history import load_canonical_schedule_at_revision

    schedule = load_canonical_schedule_at_revision(season, revision, season_root=self.root)
    if schedule is None:
        return None

    # For decisions, we need to load from the same revision
    # This is a best-effort; the durable snapshot should have both
    rev_path = revision_snapshot_path(season, revision, season_root=self.root)
    if rev_path.exists():
        try:
            import json
            data = json.loads(rev_path.read_text(encoding="utf-8"))
            if not isinstance(data.get("schedule"), dict) or not isinstance(data.get("decisions"), dict):
                return None
            return CanonicalSeasonSnapshot(
                season=data.get("season", season),
                schedule=data["schedule"],
                decisions=data["decisions"],
                export_context=data.get("export_context"),
            )
        except (json.JSONDecodeError, OSError):
            pass

    # A schedule-only archive is not a complete historical aggregate. Never
    # combine it with today's decisions or presentation evidence.
    return None
