"""Typed store adapter failures without losing canonical no-write/durability evidence."""
from __future__ import annotations

from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from .canonical_season_store import CanonicalRevisionConflictError, SeasonStateError


class GitStoreError(SeasonStateError):
    """Base error for Git-backed store operations."""


class GitStoreLockError(GitStoreError):
    """Raised when lock acquisition fails."""


class GitStoreBackupError(GitStoreError):
    """Raised when backup operations fail."""


class GitStoreMigrationError(GitStoreError):
    """Raised when migration fails."""


class StoreRevisionConflictError(CanonicalRevisionConflictError, PortError):
    """A no-write CAS rejection, compatible with native and typed port consumers."""

    def __init__(self, *, expected_revision: str, current_revision: str) -> None:
        message = (
            "Refusing canonical write: the on-disk revision "
            f"{current_revision or '<none>'} does not match the expected revision "
            f"{expected_revision or '<none>'}"
        )
        Exception.__init__(self, message)
        self.message = message
        self.code = PortErrorCode.REVISION_CONFLICT
        self.expected_revision = expected_revision
        self.current_revision = current_revision
        self.conflict = True
