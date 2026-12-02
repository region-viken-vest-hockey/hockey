"""Validated local store paths, manifest schema and canonical identity accessors."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_layout import (
    SeasonStateError,
)
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.application.ports.common import PortError, PortErrorCode


# Keep complete adapter history separate from native schedule-only archives.
REVISIONS_DIRNAME = ".store-history"
BACKUP_DIRNAME = ".store-backups"
LOCK_FILENAME = ".lock"
STORE_MANIFEST_FILENAME = "store_manifest.json"

class LocalStoreError(SeasonStateError):
    """Base error for local store operations."""


class LocalStoreLockError(LocalStoreError):
    """Raised when lock acquisition fails."""


class LocalStoreBackupError(LocalStoreError):
    """Raised when backup operations fail."""


class LocalStoreMigrationError(LocalStoreError):
    """Raised when migration fails."""


@dataclass(frozen=True)
class StoreManifest:
    """Store-level manifest recording schema version and metadata."""

    schema_version: int
    created_at: str
    layout: str
    backend: str = "local"

    @classmethod
    def create(cls, layout: str, schema_version: int = 1) -> "StoreManifest":
        return cls(
            schema_version=schema_version,
            created_at=datetime.now(timezone.utc).isoformat(),
            layout=layout,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "created_at": self.created_at,
            "layout": self.layout,
            "backend": self.backend,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StoreManifest":
        return cls(
            schema_version=data["schema_version"],
            created_at=data["created_at"],
            layout=data["layout"],
            backend=data["backend"],
        )


def _safe_child(root: Path, name: str) -> Path:
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise PortError(PortErrorCode.UNAVAILABLE, "Invalid store identifier")
    path = root / name
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise PortError(PortErrorCode.UNAVAILABLE, "Store path escapes its root")
    return path


def _season_root(config: LocalStoreConfig, season: str) -> Path:
    """Validate the season path without creating state on a read."""
    return _safe_child(Path(config.data_root).resolve(), season)


def _revisions_dir(config: LocalStoreConfig, season: str) -> Path:
    """Get the revisions directory for a season."""
    root = Path(config.data_root).resolve()
    rev_dir = _safe_child(_safe_child(root, REVISIONS_DIRNAME), season)
    return rev_dir


def _backups_dir(config: LocalStoreConfig, season: str) -> Path:
    """Get the backups directory for a season."""
    root = Path(config.data_root).resolve()
    backup_dir = _safe_child(_safe_child(root, BACKUP_DIRNAME), season)
    return backup_dir


def _lock_path(config: LocalStoreConfig, season: str) -> Path:
    """Get the lock file path for a season."""
    _season_root(config, season)
    return _safe_child(Path(config.data_root).resolve(), f".{season}.writer.lock")


def _store_manifest_path(config: LocalStoreConfig) -> Path:
    """Get the store manifest path."""
    return _safe_child(Path(config.data_root).resolve(), STORE_MANIFEST_FILENAME)


def _revision_snapshot_path(config: LocalStoreConfig, season: str, revision: str) -> Path:
    """Get the revision snapshot path."""
    return _safe_child(_revisions_dir(config, season), f"{revision}.json")


def _backup_path(config: LocalStoreConfig, season: str, backup_id: str) -> Path:
    """Get the backup directory path."""
    return _safe_child(_backups_dir(config, season), backup_id)


def _compute_revision(schedule: Mapping[str, Any], decisions: Mapping[str, Any]) -> str:
    """Compute the canonical state revision."""
    return canonical_state_revision(schedule, decisions)


def _compute_fingerprint(schedule: Mapping[str, Any]) -> str:
    """Compute the tournament fingerprint from schedule."""
    return str(schedule.get("fingerprint") or "")


def _ensure_store_manifest(config: LocalStoreConfig) -> StoreManifest:
    """Ensure the store manifest exists and return it."""
    path = _store_manifest_path(config)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            manifest = StoreManifest.from_dict(data)
            datetime.fromisoformat(manifest.created_at)
            if (type(manifest.schema_version) is not int or manifest.schema_version != config.schema_version
                    or manifest.backend != "local" or manifest.layout not in {"monolithic", "partitioned"}):
                raise ValueError("Unsupported manifest schema or layout")
            return manifest
        except (json.JSONDecodeError, OSError, ValueError, TypeError, KeyError) as exc:
            raise PortError(PortErrorCode.SCHEMA_INCOMPATIBLE, "Invalid local store manifest") from exc
    manifest = StoreManifest.create(config.layout, config.schema_version)
    from .local_store_io import _atomic_write_json
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(path, manifest.to_dict())
    return manifest
