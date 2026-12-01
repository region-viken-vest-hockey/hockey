"""Infrastructure adapters for durable repository state.

These modules own file/network/browser mechanics only. Hockey planning policy
belongs in the domain/application layers; infrastructure code here must remain
usable without understanding a single scheduling rule.
"""

from .canonical_season_store import (
    CanonicalCommitDurabilityError,
    CanonicalRevisionConflictError,
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
    DEFAULT_SEASON_ROOT,
    SeasonStateError,
)
from .legacy_canonical_season_store import (
    LegacyCanonicalSeasonStore,
)
from .local_canonical_season_store import (
    LocalCanonicalSeasonStore,
    LocalStoreError,
    LocalStoreLockError,
    LocalStoreBackupError,
    LocalStoreMigrationError,
)
from .git_canonical_season_store import (
    GitCanonicalSeasonStore,
    GitStoreError,
    GitStoreLockError,
    GitStoreBackupError,
    GitStoreMigrationError,
)

__all__ = [
    "CanonicalCommitDurabilityError",
    "CanonicalRevisionConflictError",
    "CanonicalSeasonSnapshot",
    "CanonicalSeasonStore",
    "DEFAULT_SEASON_ROOT",
    "SeasonStateError",
    "LegacyCanonicalSeasonStore",
    "LocalCanonicalSeasonStore",
    "LocalStoreError",
    "LocalStoreLockError",
    "LocalStoreBackupError",
    "LocalStoreMigrationError",
    "GitCanonicalSeasonStore",
    "GitStoreError",
    "GitStoreLockError",
    "GitStoreBackupError",
    "GitStoreMigrationError",
]