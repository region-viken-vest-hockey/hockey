"""Local layout migration and explicit writer-lease lifecycle."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_directory import EXPORT_CONTEXT_FILE_NAME
from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
    detect_layout,
)

from .local_store_support import (
    LocalStoreMigrationError,
    _compute_revision,
    _lock_path,
    _season_root,
)
from .local_store_io import (
    _read_json,
)
from .local_store_locking import (
    _season_write_lock,
)
from .local_store_payloads import (
    _load_canonical_payloads,
    _write_canonical_payloads,
)


def migrate(self, season: str, *, target_layout: str) -> Mapping[str, Any]:
    """Migrate season to target layout."""
    from tournament_scheduler.application.ports.common import PortError, PortErrorCode

    if target_layout not in (LAYOUT_MONOLITHIC, LAYOUT_PARTITIONED):
        raise PortError(PortErrorCode.UNAVAILABLE, f"Unknown target layout: {target_layout}")

    with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
        payloads = _load_canonical_payloads(self.config, season)
        if payloads is None:
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state to migrate for season '{season}'")
        current_layout = detect_layout(_season_root(self.config, season))
        if current_layout == target_layout:
            return {"season": season, "layout": target_layout, "migrated": False}

        schedule, decisions = payloads
        export_path = _season_root(self.config, season) / EXPORT_CONTEXT_FILE_NAME
        export_context = _read_json(export_path) if export_path.exists() else None
        revision = _compute_revision(schedule, decisions)

        # Create backup before migration
        from .store_backups import _create_backup_unlocked
        _create_backup_unlocked(self, season, label=f"pre-migration-{current_layout}-to-{target_layout}")

        # Write with target layout
        _write_canonical_payloads(
            self.config,
            season,
            schedule,
            decisions,
            export_context=export_context,
            layout=target_layout,
            expected_revision=revision,
        )

        # Verify migration
        new_payloads = _load_canonical_payloads(self.config, season)
        if new_payloads is None:
            raise LocalStoreMigrationError(f"Migration to {target_layout} failed: state not readable")

        new_schedule, new_decisions = new_payloads
        new_revision = _compute_revision(new_schedule, new_decisions)
        if new_revision != revision:
            raise LocalStoreMigrationError(f"Migration changed canonical revision: {revision} -> {new_revision}")

        return {
            "season": season,
            "layout": target_layout,
            "previous_layout": current_layout,
            "migrated": True,
            "canonical_state_revision": revision,
        }


def acquire_lock(self, season: str, *, timeout: float = 30.0) -> bool:
    """Acquire exclusive write lock for season. Returns True if acquired."""
    from .local_store_locking import acquire_fd
    if season in self._lock_fds:
        return False
    fd = acquire_fd(_lock_path(self.config, season), timeout)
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
