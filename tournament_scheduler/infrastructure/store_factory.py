"""Composition of explicit canonical store backends, outside the neutral ports."""
from __future__ import annotations

import os
from pathlib import Path

from tournament_scheduler.application.ports.store_config import LocalStoreConfig


def make_local_store_adapter(config: LocalStoreConfig):
    from .local_canonical_season_store import LocalCanonicalSeasonStore
    return LocalCanonicalSeasonStore(config)


def make_git_store_adapter(root: str | os.PathLike[str] = "season"):
    from .git_canonical_season_store import GitCanonicalSeasonStore
    return GitCanonicalSeasonStore(root)


def make_legacy_store_adapter(root: str | os.PathLike[str] = "season"):
    from .legacy_canonical_season_store import LegacyCanonicalSeasonStore
    return LegacyCanonicalSeasonStore(Path(root))
