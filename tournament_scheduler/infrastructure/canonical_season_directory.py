"""Where a canonical season lives below a season root, and which seasons exist there.

Callers above the persistence boundary ask these questions here instead of probing
for a canonical file by name.
"""

from __future__ import annotations

import os
from pathlib import Path

from .canonical_season_layout import MONOLITHIC_DECISIONS_FILE_NAME, SCHEDULE_FILE_NAME

DEFAULT_SEASON_ROOT = Path("season")
EXPORT_CONTEXT_FILE_NAME = "export_context.json"


def season_dir(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return Path(root) / season


def schedule_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return season_dir(season, root=root) / SCHEDULE_FILE_NAME


def decisions_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return season_dir(season, root=root) / MONOLITHIC_DECISIONS_FILE_NAME


def export_context_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    """The presentation snapshot promoted with the season.

    It is written once at promotion and holds no operational fact, so it is neither a
    manifest partition nor part of the canonical revision.
    """

    return season_dir(season, root=root) / EXPORT_CONTEXT_FILE_NAME


def season_exists(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> bool:
    """True when a promoted schedule is stored for ``season``, in either layout."""

    return schedule_path(season, root=root).exists()


def list_season_ids(root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> list[str]:
    """Every season with a promoted schedule under ``root``, in name order."""

    base = Path(root)
    if not base.is_dir():
        return []
    # Dot-directories are the store's own staging and rollback copies.
    return sorted(
        child.name for child in base.iterdir() if not child.name.startswith(".") and season_exists(child.name, root=base)
    )


__all__ = [
    "DEFAULT_SEASON_ROOT",
    "EXPORT_CONTEXT_FILE_NAME",
    "decisions_path",
    "export_context_path",
    "list_season_ids",
    "schedule_path",
    "season_dir",
    "season_exists",
]
