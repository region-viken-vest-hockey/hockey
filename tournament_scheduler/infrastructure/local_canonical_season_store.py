"""Local durable workspace canonical season store.

This is the Git-free backend that stores versioned canonical season aggregates
in a configurable per-user/workspace path. It implements the full
:class:`tournament_scheduler.application.ports.store.CanonicalStorePort`
contract with:

- Atomic compare-and-swap writes
- Revision history with snapshots
- Content-addressed evidence archive
- Recoverable backups
- Read-only projections
- Explicit layout migration
- Single-writer file locks
- Source/evidence freshness tracking
- Approvals/publication state tracking
"""

from __future__ import annotations

from . import store_facts

from pathlib import Path
from typing import Mapping

from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot, CanonicalSeasonStore, CanonicalCommitDurabilityError, SeasonStateError,
)

from .local_store_support import (
    LocalStoreBackupError,
    LocalStoreError,
    LocalStoreLockError,
    LocalStoreMigrationError,
    _compute_fingerprint,
    _compute_revision,
    _ensure_store_manifest,
    _season_root,
)
from .local_store_locking import (
    _season_read_lock,
    _season_write_lock,
)
from .local_store_payloads import (
    _load_canonical_payloads,
    _write_canonical_payloads,
)
from . import local_store_history, store_backups, local_store_views, local_store_lifecycle

class LocalCanonicalSeasonStore:
    """Local durable workspace canonical season store.

    Implements the full CanonicalStorePort contract with local filesystem storage.
    """

    backend = "local"

    def __init__(self, config: LocalStoreConfig) -> None:
        self.config = config
        self.root = Path(config.data_root).resolve()
        self._store = CanonicalSeasonStore(self.root)
        self._lock_fds: dict[str, int] = {}
        _ensure_store_manifest(config)

    def has_state(self, season: str) -> bool:
        """Return True when canonical state exists for season."""
        _season_root(self.config, season)
        return self._store.has_state(season)

    def load(self, season: str) -> CanonicalSeasonSnapshot:
        """Load the complete canonical state for season."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        _season_root(self.config, season)
        with _season_read_lock(self.config, season):
            if not self._store.has_state(season):
                raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")
            try:
                return self._store.load(season)
            except SeasonStateError as exc:
                raise PortError(PortErrorCode.SCHEMA_INCOMPATIBLE, str(exc)) from exc

    def writer_available(self, season: str) -> bool:
        """Observe the outer local lease and the underlying native swap lock."""
        if not self.acquire_lock(season, timeout=0):
            return False
        try:
            return self._store.writer_available(season)
        finally:
            self.release_lock(season)

    def write(
        self,
        snapshot: CanonicalSeasonSnapshot,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: Mapping[str, bytes] | None = None,
    ) -> None:
        """Install the whole snapshot atomically with optional CAS."""
        season = snapshot.season

        with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
            # The native swap owner performs absence and CAS checks under its
            # installation lock; do not reconstruct a competing pre-check here.
            _write_canonical_payloads(
                self.config,
                season,
                snapshot.schedule,
                snapshot.decisions,
                export_context=snapshot.export_context,
                extra_evidence=extra_evidence,
                expected_revision=expected_revision,
                require_absent=require_absent,
            )

            # The aggregate is installed. A failed history/finalization step is
            # committed/uncertain, never a no-write rejection.
            try:
                if self.config.enable_revision_history:
                    revision = _compute_revision(snapshot.schedule, snapshot.decisions)
                    self._record_revision_snapshot(season, revision, snapshot)
                    self._prune_history(season)
            except Exception as exc:
                raise CanonicalCommitDurabilityError("Committed local state but revision history could not be finalized") from exc

    def revision(self, season: str) -> str | None:
        """Return the current canonical revision for season."""
        with _season_read_lock(self.config, season):
            return self._load_revision_unlocked(season)

    def _load_revision_unlocked(self, season: str) -> str | None:
        """Load revision without acquiring lock (caller must hold lock)."""
        payloads = _load_canonical_payloads(self.config, season)
        if payloads is None:
            return None
        schedule, decisions = payloads
        return _compute_revision(schedule, decisions)

    def fingerprint(self, season: str) -> str | None:
        """Return the current tournament fingerprint for season."""
        with _season_read_lock(self.config, season):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                return None
            schedule, _ = payloads
            return _compute_fingerprint(schedule)

    def layout(self, season: str) -> str:
        _season_root(self.config, season)
        return self._store.layout(season)

    def has_decisions(self, season: str) -> bool:
        _season_root(self.config, season)
        return self._store.has_decisions(season)

    def decisions_path(self, season: str) -> Path:
        return _season_root(self.config, season) / "decisions.json"

    def decisions_bytes(self, season: str) -> bytes:
        _season_root(self.config, season)
        return self._store.decisions_bytes(season)

    def load_export_context(self, season: str):
        return self.load(season).export_context

    list_revisions = local_store_history.list_revisions
    load_at_revision = local_store_history.load_at_revision
    _record_revision_snapshot = local_store_history._record_revision_snapshot
    _prune_history = local_store_history._prune_history
    create_backup = store_backups.create_backup
    restore_backup = store_backups.restore_backup
    list_backups = store_backups.list_backups
    projection = local_store_views.projection
    migrate = local_store_lifecycle.migrate
    acquire_lock = local_store_lifecycle.acquire_lock
    release_lock = local_store_lifecycle.release_lock
    source_freshness = store_facts.source_freshness
    approvals_state = store_facts.approvals_state


__all__ = ["LocalCanonicalSeasonStore", "LocalStoreError", "LocalStoreLockError", "LocalStoreBackupError", "LocalStoreMigrationError"]
