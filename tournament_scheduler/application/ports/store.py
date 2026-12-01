"""Canonical store port and factory functions."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    from tournament_scheduler.infrastructure.git_canonical_season_store import GitCanonicalSeasonStore

from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot


@dataclass(frozen=True)
class LocalStoreConfig:
    """Configuration for the local canonical season store."""

    data_root: str | os.PathLike[str]
    layout: str = "partitioned"
    schema_version: int = 1
    enable_revision_history: bool = True
    enable_evidence_archive: bool = True
    enable_recoverable_backups: bool = True
    enable_single_writer_lock: bool = True
    max_concurrent_readers: int = 10
    default_privacy_classification: str = "public"
    lock_timeout: float = 30.0
    max_history_entries: int = 10


class CanonicalStorePort(Protocol):
    """Port for canonical season storage - abstracts local and Git-backed backends."""

    # Core storage operations
    def write(
        self,
        season: str,
        schedule: dict,
        decisions: dict,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: dict[str, bytes] | None = None,
    ) -> None: ...

    def load(self, season: str) -> CanonicalSeasonSnapshot | None: ...

    def fingerprint(self, season: str) -> str | None: ...

    def layout(self, season: str) -> str: ...

    def has_decisions(self, season: str) -> bool: ...

    def decisions_bytes(self, season: str) -> bytes: ...

    def load_export_context(self, season: str) -> dict[str, Any] | None: ...

    def list_revisions(self, season: str) -> list[str]: ...

    # Source freshness and approvals tracking
    def update_source_freshness(self, season: str, source_fingerprint: str, fresh: bool) -> None: ...

    def get_source_freshness(self, season: str) -> dict[str, bool] | None: ...

    def record_approval(self, season: str, approval: dict[str, Any]) -> None: ...

    def get_approvals(self, season: str) -> list[dict[str, Any]] | None: ...

    # Migration
    def migrate_from_git(self, git_root: str, season: str) -> CanonicalSeasonSnapshot: ...

    def migrate_to_git(self, season: str, git_root: str) -> None: ...


@dataclass(frozen=True)
class ReadinessReport:
    """Standardized readiness report for operate-preflight."""

    store_type: str  # "git" or "local"
    schema_version: int
    store_revision: str
    store_fingerprint: str
    schema_ok: bool
    version_ok: bool
    lock_ok: bool
    sources_fresh: bool
    evidence_fresh: bool
    approvals_ok: bool
    publish_state_ok: bool
    operator_permissions_ok: bool
    overall: str  # "READY" or "REVIEW_REQUIRED"
    details: dict[str, Any]


def make_local_store_adapter(config: LocalStoreConfig) -> LocalCanonicalSeasonStore:
    """Factory returning a LocalCanonicalSeasonStore tied to config."""
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    return LocalCanonicalSeasonStore(config)


def make_git_store_adapter(root: str | os.PathLike[str] = "season") -> GitCanonicalSeasonStore:
    """Factory returning a GitCanonicalSeasonStore tied to root."""
    from tournament_scheduler.infrastructure.git_canonical_season_store import GitCanonicalSeasonStore
    return GitCanonicalSeasonStore(root)


def make_legacy_store_adapter(root: str | os.PathLike[str] = "season") -> LegacyCanonicalSeasonStore:
    """Factory returning a LegacyCanonicalSeasonStore tied to root."""
    from tournament_scheduler.infrastructure.legacy_canonical_season_store import LegacyCanonicalSeasonStore
    return LegacyCanonicalSeasonStore(root)


class LegacyCanonicalSeasonStore(Protocol):
    """Legacy CanonicalSeasonStore interface for backward compatibility."""

    def write(
        self,
        season: str,
        schedule: dict,
        decisions: dict,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: dict[str, bytes] | None = None,
    ) -> None: ...

    def load(self, season: str) -> CanonicalSeasonSnapshot | None: ...

    def fingerprint(self, season: str) -> str | None: ...

    def layout(self, season: str) -> str: ...

    def has_decisions(self, season: str) -> bool: ...

    def decisions_bytes(self, season: str) -> bytes: ...

    def load_export_context(self, season: str) -> dict[str, Any] | None: ...

    def list_revisions(self, season: str) -> list[str]: ...

    def update_source_freshness(self, season: str, source_fingerprint: str, fresh: bool) -> None: ...

    def get_source_freshness(self, season: str) -> dict[str, bool] | None: ...

    def record_approval(self, season: str, approval: dict[str, Any]) -> None: ...

    def get_approvals(self, season: str) -> list[dict[str, Any]] | None: ...

    def migrate_from_git(self, git_root: str, season: str) -> CanonicalSeasonSnapshot: ...

    def migrate_to_git(self, season: str, git_root: str) -> None: ...
