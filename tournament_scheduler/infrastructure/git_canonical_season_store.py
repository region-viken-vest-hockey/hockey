"""Git-backed canonical season store adapter.

This adapter wraps the existing ``CanonicalSeasonStore`` and repository sync
behavior to provide a Git-backed implementation of the
:class:`tournament_scheduler.application.ports.store.CanonicalStorePort`
contract. It delegates to the current canonical store/repo sync behavior.
"""

from __future__ import annotations

from . import store_facts

import os
from pathlib import Path
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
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
)
from tournament_scheduler.infrastructure.canonical_season_migration import migrate_season_to_partitioned
from tournament_scheduler.season.state import canonical_state_revision

from . import git_store_history, store_backups, git_store_views
from .store_errors import (
    StoreRevisionConflictError, GitStoreError, GitStoreLockError,
    GitStoreBackupError, GitStoreMigrationError,
)


class GitCanonicalSeasonStore:
    """Git-backed canonical season store adapter.

    Delegates to the existing CanonicalSeasonStore and repository sync
    behavior. The season root is expected to be a Git-tracked directory.
    """

    backend = "git"

    def __init__(self, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> None:
        self.root = Path(root).resolve()
        self._store = CanonicalSeasonStore(self.root)
        self.config = LocalStoreConfig(data_root=self.root)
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
            code = PortErrorCode.SCHEMA_INCOMPATIBLE if self._store.has_state(season) else PortErrorCode.NOT_FOUND
            raise PortError(code, str(exc)) from exc

    def writer_available(self, season: str) -> bool:
        return self._store.writer_available(season)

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
            raise StoreRevisionConflictError(
                expected_revision=exc.expected_revision, current_revision=exc.current_revision
            ) from exc
        except CanonicalCommitDurabilityError:
            # Installed state is authoritative; never turn this into a no-write error.
            raise
        except SeasonStateError as exc:
            if "already exists" in str(exc):
                raise PortError(PortErrorCode.UNAVAILABLE, str(exc)) from exc
            raise PortError(PortErrorCode.UNAVAILABLE, f"Write failed: {exc}") from exc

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

    def decisions_path(self, season: str) -> Path:
        """Return the path to decisions.json for backup."""
        return self._store.decisions_path(season)

    def decisions_bytes(self, season: str) -> bytes:
        """Return the raw decisions.json bytes for backup."""
        return self._store.decisions_bytes(season)

    def load_export_context(self, season: str) -> dict[str, Any] | None:
        """Load the export context for season."""
        return self._store.load_export_context(season)

    list_revisions = git_store_history.list_revisions

    _git_revision_list = git_store_history._git_revision_list

    _git_repo_root = git_store_history._git_repo_root

    load_at_revision = git_store_history.load_at_revision

    create_backup = store_backups.create_backup

    restore_backup = store_backups.restore_backup

    list_backups = store_backups.list_backups

    projection = git_store_views.projection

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
        from .local_store_locking import acquire_fd
        from .local_store_support import _safe_child
        _safe_child(self.root, season)
        if season in self._lock_fds:
            return False
        from .canonical_season_locking import season_lock_path
        fd = acquire_fd(season_lock_path(self._store.directory(season)), timeout)
        if fd is None:
            return False
        self._lock_fds[season] = fd
        return True

    def release_lock(self, season: str) -> None:
        """Release exclusive write lock for season."""
        from .local_store_locking import release_fd
        fd = self._lock_fds.pop(season, None)
        if fd is not None:
            release_fd(fd)

    source_freshness = store_facts.source_freshness

    _git_status = git_store_views._git_status

    approvals_state = store_facts.approvals_state


__all__ = [
    "GitCanonicalSeasonStore",
    "GitStoreError",
    "GitStoreLockError",
    "GitStoreBackupError",
    "GitStoreMigrationError",
]