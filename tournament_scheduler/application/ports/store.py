"""Canonical season store port: load, revision-checked atomic write, history.

The legacy filesystem/Git-backed ``infrastructure.canonical_season_store`` is the
reference adapter; a local durable workspace is a second adapter. Mutation,
verification and revision semantics stay in ``CanonicalSeasonService``: a store
only persists a complete snapshot atomically and reports typed failures.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from .common import PortCapabilities, PortErrorCode, PortError

STORE_FEATURES = frozenset({
    "atomic_write",
    "revision_cas",
    "revision_history",
    "evidence_archive",
    "recoverable_backup",
    "read_only_projections",
    "explicit_migration",
    "single_writer_lock",
    "source_freshness",
    "approvals_publish_state",
})


@runtime_checkable
class CanonicalStorePort(Protocol):
    """Persistence of one season's complete canonical state.

    Target contract (what the application may rely on once an adapter sits
    behind the phase-2 translation boundary, ADR 0009):

    * ``load`` returns schedule, decisions and export context together or raises
      ``PortError(NOT_FOUND | SCHEMA_INCOMPATIBLE | UNAVAILABLE)``; never a half state.
    * ``write`` installs the whole snapshot atomically. With ``expected_revision``
      it is a compare-and-swap and raises ``PortError(REVISION_CONFLICT)`` when
      the stored revision differs. ``require_absent`` refuses to overwrite.
    * A failed write leaves the previous state intact.
    * ``revision`` / ``fingerprint`` return the current canonical revision and
      tournament fingerprint.
    * ``history`` lists recorded revisions; ``load_at_revision`` retrieves a
      historical snapshot.
    * ``create_backup`` / ``restore_backup`` provide recoverable backup.
    * ``projection`` returns a read-only view of the canonical state.
    * ``migrate`` performs explicit layout migration.
    * ``acquire_lock`` / ``release_lock`` for single-writer coordination.
    * ``source_freshness`` / ``approvals_state`` for operate preflight checks.

    Legacy status: the unchanged ``CanonicalSeasonStore`` already satisfies the
    structural methods and the atomicity/CAS/preservation *behavior*, but still
    raises its own exceptions (``CanonicalRevisionConflictError``,
    ``SeasonStateError``, ``OSError``). Translating them to ``PortError`` belongs
    to the phase-2 adapter boundary; until then callers must not assume
    ``PortError`` from the legacy store.
    """

    def has_state(self, season: str) -> bool: ...

    def load(self, season: str) -> Any: ...

    def write(
        self,
        snapshot: Any,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
    ) -> None: ...

    def revision(self, season: str) -> str | None: ...

    def fingerprint(self, season: str) -> str | None: ...

    def list_revisions(self, season: str) -> list[str]: ...

    def load_at_revision(self, season: str, revision: str) -> Any | None: ...

    def create_backup(self, season: str, *, label: str | None = None) -> str: ...

    def restore_backup(self, season: str, backup_id: str) -> None: ...

    def list_backups(self, season: str) -> list[Mapping[str, Any]]: ...

    def projection(self, season: str, *, include: frozenset[str] | None = None) -> Mapping[str, Any]: ...

    def migrate(self, season: str, *, target_layout: str) -> Mapping[str, Any]: ...

    def acquire_lock(self, season: str, *, timeout: float = 30.0) -> bool: ...

    def release_lock(self, season: str) -> None: ...

    def source_freshness(self, season: str) -> Mapping[str, Any]: ...

    def approvals_state(self, season: str) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class LocalStoreConfig:
    """Configuration for the local durable workspace store.

    The root directory is where all season data lives. It should be outside
    Git control (e.g., ``~/.rvv/seasons`` or a per-workspace path).
    """

    root: str
    """Absolute path to the root directory for all season data."""

    layout: str = "partitioned"
    """Physical layout: 'monolithic' or 'partitioned'."""

    schema_version: int = 1
    """Store schema version for forward compatibility."""

    enable_evidence_archive: bool = True
    """Whether to maintain the content-addressed evidence archive."""

    enable_revision_history: bool = True
    """Whether to keep revision snapshots for history."""

    max_history_entries: int = 100
    """Maximum number of revision snapshots to retain."""

    backup_retention_days: int = 30
    """How long to keep recoverable backups."""

    lock_timeout: float = 30.0
    """Default lock acquisition timeout in seconds."""


#
# Local durable workspace store implementation
#
# The full implementation lives in infrastructure.local_canonical_season_store
# to keep the port layer clean. This module only exports the config, factory,
# and capability helpers.
#


def make_local_store_adapter(config: LocalStoreConfig) -> "LocalCanonicalSeasonStore":
    """Factory returning a :class:`LocalCanonicalSeasonStore` tied to *config*.

    The root directory is where all season snapshots live. It is the caller's
    responsibility to keep this directory outside of Git control and to
    provision appropriate file-system permissions.
    """
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore

    return LocalCanonicalSeasonStore(config)


def local_store_capabilities(adapter_id: str) -> PortCapabilities:
    """Return store PortCapabilities with the full feature set."""
    return PortCapabilities(adapter_id=adapter_id, features=STORE_FEATURES)


#
# Git-backed adapter (delegates to existing canonical store/repo sync)
#


def make_git_store_adapter(root: str | os.PathLike[str] = "season") -> "GitCanonicalSeasonStore":
    """Factory returning a :class:`GitCanonicalSeasonStore` tied to *root*.

    The root is the Git-tracked season directory (e.g., "season"). This adapter
    delegates to the existing ``CanonicalSeasonStore`` and repository sync
    behavior for Git-backed operation.
    """
    from tournament_scheduler.infrastructure.git_canonical_season_store import GitCanonicalSeasonStore

    return GitCanonicalSeasonStore(root)


def git_store_capabilities(adapter_id: str) -> PortCapabilities:
    """Return store PortCapabilities for the Git-backed adapter."""
    return PortCapabilities(adapter_id=adapter_id, features=STORE_FEATURES)