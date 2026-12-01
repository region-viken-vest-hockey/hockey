"""Git-backed canonical season store adapter.

This adapter wraps the existing ``CanonicalSeasonStore`` and repository sync
behavior to provide a Git-backed implementation of the
:class:`tournament_scheduler.application.ports.store.CanonicalStorePort`
contract. It delegates to the current canonical store/repo sync behavior.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalCommitDurabilityError,
    CanonicalRevisionConflictError,
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
    DEFAULT_SEASON_ROOT,
    SeasonStateError,
)
from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
    detect_layout,
)
from tournament_scheduler.infrastructure.canonical_season_migration import migrate_season_to_partitioned
from tournament_scheduler.infrastructure.canonical_revision_history import (
    load_canonical_schedule_at_revision,
    revision_snapshot_path,
)
from tournament_scheduler.infrastructure.canonical_compaction_backup import (
    create_compaction_backup,
    list_compaction_backups,
    load_compaction_backup,
    backup_dir,
)
from tournament_scheduler.season.state import canonical_state_revision

try:  # pragma: no cover - platform dependent
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


class GitStoreError(SeasonStateError):
    """Base error for Git-backed store operations."""


class GitStoreLockError(GitStoreError):
    """Raised when lock acquisition fails."""


class GitStoreBackupError(GitStoreError):
    """Raised when backup operations fail."""


class GitStoreMigrationError(GitStoreError):
    """Raised when migration fails."""


class GitCanonicalSeasonStore:
    """Git-backed canonical season store adapter.

    Delegates to the existing CanonicalSeasonStore and repository sync
    behavior. The season root is expected to be a Git-tracked directory.
    """

    def __init__(self, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> None:
        self.root = Path(root).resolve()
        self._store = CanonicalSeasonStore(self.root)
        self._lock_fds: dict[str, int] = {}

    # -- CanonicalStorePort protocol methods --

    def has_state(self, season: str) -> bool:
        """Return True when canonical state exists for season."""
        return self._store.has_state(season)

    def load(self, season: str) -> CanonicalSeasonSnapshot:
        """Load the complete canonical state for season."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        try:
            return self._store.load(season)
        except SeasonStateError as exc:
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}': {exc}") from exc

    def write(
        self,
        snapshot: CanonicalSeasonSnapshot,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: Mapping[str, bytes] | None = None,
    ) -> None:
        """Install the whole snapshot atomically with optional CAS."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        try:
            self._store.write(
                snapshot,
                require_absent=require_absent,
                expected_revision=expected_revision,
                extra_evidence=extra_evidence,
            )
        except CanonicalRevisionConflictError as exc:
            raise PortError(PortErrorCode.REVISION_CONFLICT, str(exc)) from exc
        except SeasonStateError as exc:
            if "already exists" in str(exc):
                raise PortError(PortErrorCode.UNAVAILABLE, str(exc)) from exc
            raise PortError(PortErrorCode.UNAVAILABLE, f"Write failed: {exc}") from exc
        except CanonicalCommitDurabilityError as exc:
            # Committed but durability uncertain - treat as success with warning
            raise PortError(PortErrorCode.UNAVAILABLE, f"Committed but durability uncertain: {exc}") from exc

    def revision(self, season: str) -> str | None:
        """Return the current canonical revision for season."""
        if not self.has_state(season):
            return None
        snapshot = self._store.load(season)
        return canonical_state_revision(snapshot.schedule, snapshot.decisions)

    def fingerprint(self, season: str) -> str | None:
        """Return the current tournament fingerprint for season."""
        if not self.has_state(season):
            return None
        snapshot = self._store.load(season)
        return str(snapshot.schedule.get("fingerprint") or "")

    def layout(self, season: str) -> str:
        """Return the physical layout for season."""
        return self._store.layout(season)

    def has_decisions(self, season: str) -> bool:
        """Return True when decisions exist for season."""
        return self._store.has_decisions(season)

    def decisions_bytes(self, season: str) -> bytes:
        """Return the raw decisions.json bytes for backup."""
        return self._store.decisions_bytes(season)

    def load_export_context(self, season: str) -> dict[str, Any] | None:
        """Load the export context for season."""
        return self._store.load_export_context(season)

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
                return CanonicalSeasonSnapshot(
                    season=data.get("season", season),
                    schedule=data.get("schedule", {}),
                    decisions=data.get("decisions", {}),
                    export_context=data.get("export_context"),
                )
            except (json.JSONDecodeError, OSError):
                pass

        # Fallback: load current decisions (may not match revision)
        try:
            current = self._store.load(season)
            return CanonicalSeasonSnapshot(
                season=season,
                schedule=schedule,
                decisions=current.decisions,
                export_context=current.export_context,
            )
        except SeasonStateError:
            return None

    def create_backup(self, season: str, *, label: str | None = None) -> str:
        """Create a recoverable backup of the current canonical state."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        if not self.has_state(season):
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state to backup for season '{season}'")

        snapshot = self._store.load(season)
        revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
        fingerprint = str(snapshot.schedule.get("fingerprint") or "")

        # Use the existing compaction backup mechanism
        decisions_bytes = self._store.decisions_bytes(season)
        manifest = create_compaction_backup(
            season=season,
            decisions_bytes=decisions_bytes,
            source_canonical_revision=revision,
            schedule_fingerprint=fingerprint,
            original_path=str(self._store.decisions_path(season)),
            actor="operator",
            note=label or "manual backup",
            created_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            history_event_count=len(snapshot.decisions.get("history", [])),
            compacted_event_indices=[],
            archived_evidence_hashes=[],
            root=self.root,
        )
        return manifest["backup_id"]

    def restore_backup(self, season: str, backup_id: str) -> None:
        """Restore canonical state from a backup."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        try:
            manifest, decisions_bytes = load_compaction_backup(season, backup_id, root=self.root)
        except Exception as exc:
            raise PortError(PortErrorCode.NOT_FOUND, f"Backup '{backup_id}' not found: {exc}") from exc

        # Load the schedule from the backup revision
        revision = manifest["source_canonical_revision"]
        schedule = load_canonical_schedule_at_revision(season, revision, season_root=self.root)
        if schedule is None:
            raise GitStoreBackupError(f"Cannot load schedule for revision {revision}")

        # Load current export_context
        export_context = self._store.load_export_context(season)

        # Write restored state
        restored_snapshot = CanonicalSeasonSnapshot(
            season=season,
            schedule=schedule,
            decisions=json.loads(decisions_bytes.decode("utf-8")),
            export_context=export_context,
        )
        self.write(restored_snapshot, require_absent=False)

    def list_backups(self, season: str) -> list[Mapping[str, Any]]:
        """List all backups for season, newest first."""
        return list_compaction_backups(season, root=self.root)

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

    def migrate(self, season: str, *, target_layout: str) -> Mapping[str, Any]:
        """Migrate season to target layout."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        if target_layout not in (LAYOUT_MONOLITHIC, LAYOUT_PARTITIONED):
            raise PortError(PortErrorCode.UNAVAILABLE, f"Unknown target layout: {target_layout}")

        current_layout = self._store.layout(season)
        if current_layout == target_layout:
            return {"season": season, "layout": target_layout, "migrated": False}

        if target_layout == LAYOUT_PARTITIONED:
            try:
                result = migrate_season_to_partitioned(season, root=self.root)
                return result
            except SeasonStateError as exc:
                raise GitStoreMigrationError(f"Migration failed: {exc}") from exc
        else:
            # Migration to monolithic not supported (would lose partition structure)
            raise PortError(PortErrorCode.UNSUPPORTED_FEATURE, "Migration to monolithic layout not supported")

    def acquire_lock(self, season: str, *, timeout: float = 30.0) -> bool:
        """Acquire exclusive write lock for season."""
        # The CanonicalSeasonStore uses its own locking via _season_directory_lock
        # We can't easily expose a non-blocking acquire, so we return True
        # and let the write operation handle locking.
        return True

    def release_lock(self, season: str) -> None:
        """Release exclusive write lock for season."""
        # No-op for Git-backed store (locking is internal to write operations)
        pass

    def source_freshness(self, season: str) -> Mapping[str, Any]:
        """Return source/evidence freshness information for operate preflight."""
        if not self.has_state(season):
            return {
                "season": season,
                "has_state": False,
                "evidence_fresh": False,
                "sources_fresh": False,
                "reason": "no_canonical_state",
                "backend": "git",
            }

        snapshot = self._store.load(season)
        revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
        fingerprint = str(snapshot.schedule.get("fingerprint") or "")

        # Check evidence archive
        evidence_dir = self.root / season / "evidence"
        evidence_fresh = evidence_dir.exists() and any(evidence_dir.iterdir())

        # Check source freshness from decisions
        source_freshness = snapshot.decisions.get("decisions", {}).get("source_freshness", {})
        sources_fresh = bool(source_freshness.get("all_fresh", False))

        # Check Git status
        git_status = self._git_status()

        return {
            "season": season,
            "has_state": True,
            "revision": revision,
            "fingerprint": fingerprint,
            "evidence_fresh": evidence_fresh,
            "sources_fresh": sources_fresh,
            "source_freshness_detail": source_freshness,
            "git_status": git_status,
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "backend": "git",
        }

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

    def approvals_state(self, season: str) -> Mapping[str, Any]:
        """Return approvals/publication state for operate preflight."""
        if not self.has_state(season):
            return {
                "season": season,
                "has_state": False,
                "published": False,
                "approved_tournaments": [],
                "reason": "no_canonical_state",
                "backend": "git",
            }

        snapshot = self._store.load(season)
        decisions_obj = snapshot.decisions.get("decisions", {})

        # Check publication state
        season_lifecycle = decisions_obj.get("season_lifecycle", {})
        published = season_lifecycle.get("status") == "published"

        # Get approved tournaments
        approvals = decisions_obj.get("approvals", {})
        approved_tournaments = [
            tid for tid, approval in approvals.items()
            if approval.get("status") == "approved"
        ]

        return {
            "season": season,
            "has_state": True,
            "published": published,
            "season_lifecycle": season_lifecycle,
            "approved_tournaments": approved_tournaments,
            "approvals": approvals,
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "backend": "git",
        }


__all__ = [
    "GitCanonicalSeasonStore",
    "GitStoreError",
    "GitStoreLockError",
    "GitStoreBackupError",
    "GitStoreMigrationError",
]