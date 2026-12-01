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

import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.application.ports.store import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_layout import (
    DECISIONS_SCHEMA_VERSION,
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
    MANIFEST_FILE_NAME,
    MONOLITHIC_DECISIONS_FILE_NAME,
    PARTITIONED_LAYOUT_VERSION,
    SCHEDULE_FILE_NAME,
    SEASON_STATE_SCHEMA_VERSION,
    SeasonStateError,
    decode_layout,
    detect_layout,
    encode_layout,
    json_bytes,
    load_json,
    validate_decisions_payload,
    validate_schedule_payload,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalCommitDurabilityError,
    CanonicalRevisionConflictError,
    CanonicalSeasonSnapshot,
    EVIDENCE_DIR_NAME,
)
from tournament_scheduler.season.state import canonical_state_revision, compute_canonical_state_revision

try:  # pragma: no cover - platform dependent
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

REVISIONS_DIRNAME = "revisions"
BACKUP_DIRNAME = "backups"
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
            schema_version=int(data.get("schema_version", 1)),
            created_at=str(data.get("created_at", "")),
            layout=str(data.get("layout", LAYOUT_PARTITIONED)),
            backend=str(data.get("backend", "local")),
        )


def _season_root(config: LocalStoreConfig, season: str) -> Path:
    """Get the season root directory, ensuring it exists."""
    root = Path(config.root).resolve()
    season_dir = root / season
    season_dir.mkdir(parents=True, exist_ok=True)
    return season_dir


def _revisions_dir(config: LocalStoreConfig, season: str) -> Path:
    """Get the revisions directory for a season."""
    root = Path(config.root).resolve()
    rev_dir = root / REVISIONS_DIRNAME / season
    rev_dir.mkdir(parents=True, exist_ok=True)
    return rev_dir


def _backups_dir(config: LocalStoreConfig, season: str) -> Path:
    """Get the backups directory for a season."""
    root = Path(config.root).resolve()
    backup_dir = root / BACKUP_DIRNAME / season
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _lock_path(config: LocalStoreConfig, season: str) -> Path:
    """Get the lock file path for a season."""
    return _season_root(config, season) / LOCK_FILENAME


def _store_manifest_path(config: LocalStoreConfig) -> Path:
    """Get the store manifest path."""
    return Path(config.root).resolve() / STORE_MANIFEST_FILENAME


def _revision_snapshot_path(config: LocalStoreConfig, season: str, revision: str) -> Path:
    """Get the revision snapshot path."""
    return _revisions_dir(config, season) / f"{revision}.json"


def _backup_path(config: LocalStoreConfig, season: str, backup_id: str) -> Path:
    """Get the backup directory path."""
    return _backups_dir(config, season) / backup_id


def _compute_revision(schedule: Mapping[str, Any], decisions: Mapping[str, Any]) -> str:
    """Compute the canonical state revision."""
    return compute_canonical_state_revision(schedule, decisions)


def _compute_fingerprint(schedule: Mapping[str, Any]) -> str:
    """Compute the tournament fingerprint from schedule."""
    return str(schedule.get("fingerprint") or "")


def _ensure_store_manifest(config: LocalStoreConfig) -> StoreManifest:
    """Ensure the store manifest exists and return it."""
    path = _store_manifest_path(config)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return StoreManifest.from_dict(data)
        except (json.JSONDecodeError, OSError):
            pass
    manifest = StoreManifest.create(config.layout, config.schema_version)
    path.write_text(json.dumps(manifest.to_dict(), indent=2), encoding="utf-8")
    return manifest


@contextmanager
def _season_write_lock(config: LocalStoreConfig, season: str, *, timeout: float = 30.0):
    """Acquire exclusive write lock for a season directory.

    Uses fcntl flock on a lock file. Blocks until acquired or timeout.
    """
    lock_file = _lock_path(config, season)
    lock_file.parent.mkdir(parents=True, exist_ok=True)

    if fcntl is None:  # pragma: no cover - Windows fallback
        yield
        return

    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        start = time.monotonic()
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() - start >= timeout:
                    raise LocalStoreLockError(f"Could not acquire lock for season {season} within {timeout}s")
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def _season_read_lock(config: LocalStoreConfig, season: str):
    """Acquire shared read lock for a season directory.

    Uses fcntl flock on a lock file. Multiple readers can coexist.
    """
    lock_file = _lock_path(config, season)
    lock_file.parent.mkdir(parents=True, exist_ok=True)

    if fcntl is None:  # pragma: no cover - Windows fallback
        yield
        return

    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _fsync_file(path: Path) -> None:
    """fsync a file to ensure durability."""
    if os.name == "nt":
        return
    with path.open("rb") as f:
        os.fsync(f.fileno())


def _fsync_directory(path: Path) -> None:
    """fsync a directory to ensure entry durability."""
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write_json(path: Path, data: Mapping[str, Any]) -> None:
    """Atomically write JSON data to a file using temp + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        _fsync_file(tmp_path)
        os.replace(tmp_path, path)
        _fsync_directory(path.parent)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    """Read JSON from a file, returning None if not found or invalid."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _load_canonical_payloads(config: LocalStoreConfig, season: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Load schedule and decisions from the season directory."""
    season_dir = _season_root(config, season)
    layout = detect_layout(season_dir)

    if layout == LAYOUT_PARTITIONED:
        manifest_path = season_dir / MANIFEST_FILE_NAME
        if not manifest_path.exists():
            return None
        try:
            return decode_layout(season_dir, season)
        except SeasonStateError:
            return None
    else:
        schedule_path = season_dir / SCHEDULE_FILE_NAME
        decisions_path = season_dir / MONOLITHIC_DECISIONS_FILE_NAME
        if not schedule_path.exists() or not decisions_path.exists():
            return None
        try:
            schedule = validate_schedule_payload(load_json(schedule_path))
            decisions = validate_decisions_payload(load_json(decisions_path))
            return schedule, decisions
        except SeasonStateError:
            return None


def _write_canonical_payloads(
    config: LocalStoreConfig,
    season: str,
    schedule: Mapping[str, Any],
    decisions: Mapping[str, Any],
    *,
    export_context: Mapping[str, Any] | None = None,
    extra_evidence: Mapping[str, bytes] | None = None,
    layout: str | None = None,
) -> None:
    """Write canonical payloads to the season directory atomically."""
    season_dir = _season_root(config, season)
    target_layout = layout or config.layout

    # Prepare staged directory
    parent = season_dir.parent
    staging = Path(tempfile.mkdtemp(prefix=f".{season_dir.name}.", suffix=".tmp", dir=parent))
    backup = parent / f".{season_dir.name}.backup"

    try:
        # Encode layout
        files = encode_layout(season, schedule, decisions, target_layout)

        # Write all files to staging
        for rel_path, data in files.items():
            (staging / rel_path).parent.mkdir(parents=True, exist_ok=True)
            (staging / rel_path).write_bytes(data)
            _fsync_file(staging / rel_path)

        # Write export_context if provided
        if export_context is not None:
            (staging / "export_context.json").write_bytes(json_bytes(export_context))
            _fsync_file(staging / "export_context.json")

        # Write extra_evidence if provided
        if extra_evidence:
            for rel_path, data in extra_evidence.items():
                (staging / rel_path).parent.mkdir(parents=True, exist_ok=True)
                (staging / rel_path).write_bytes(data)
                _fsync_file(staging / rel_path)

        # Carry forward evidence archive if it exists
        evidence_src = season_dir / EVIDENCE_DIR_NAME
        if evidence_src.exists():
            evidence_dst = staging / EVIDENCE_DIR_NAME
            if os.name != "nt":
                try:
                    shutil.copytree(evidence_src, evidence_dst, copy_function=os.link)
                except OSError:
                    shutil.copytree(evidence_src, evidence_dst)
            else:
                shutil.copytree(evidence_src, evidence_dst)

        _fsync_directory(staging)

        # Atomic swap
        if season_dir.exists():
            if backup.exists():
                shutil.rmtree(backup)
            os.replace(season_dir, backup)
            _fsync_directory(parent)
            try:
                os.replace(staging, season_dir)
            except Exception:
                os.replace(backup, season_dir)
                _fsync_directory(parent)
                raise
            _fsync_directory(parent)
            shutil.rmtree(backup, ignore_errors=True)
            _fsync_directory(parent)
        else:
            os.replace(staging, season_dir)
            _fsync_directory(parent)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


class LocalCanonicalSeasonStore:
    """Local durable workspace canonical season store.

    Implements the full CanonicalStorePort contract with local filesystem storage.
    """

    def __init__(self, config: LocalStoreConfig) -> None:
        self.config = config
        _ensure_store_manifest(config)

    # -- CanonicalStorePort protocol methods --

    def has_state(self, season: str) -> bool:
        """Return True when canonical state exists for season."""
        payloads = _load_canonical_payloads(self.config, season)
        return payloads is not None

    def load(self, season: str) -> CanonicalSeasonSnapshot:
        """Load the complete canonical state for season."""
        with _season_read_lock(self.config, season):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                from tournament_scheduler.application.ports.common import PortError, PortErrorCode
                raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")

            schedule, decisions = payloads
            export_context = None
            export_path = _season_root(self.config, season) / "export_context.json"
            if export_path.exists():
                export_context = _read_json(export_path)

        revision = _compute_revision(schedule, decisions)
        fingerprint = _compute_fingerprint(schedule)

        return CanonicalSeasonSnapshot(
            season=season,
            schedule=dict(schedule),
            decisions=dict(decisions),
            export_context=dict(export_context) if export_context else None,
        )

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

        season = snapshot.season

        with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
            # Check require_absent
            if require_absent and self.has_state(season):
                raise PortError(
                    PortErrorCode.UNAVAILABLE,
                    f"Season '{season}' already has canonical state; use require_absent=False or provide expected_revision",
                )

            # Check CAS
            if expected_revision is not None:
                current = self._load_revision_unlocked(season)
                if current != expected_revision:
                    raise PortError(
                        PortErrorCode.REVISION_CONFLICT,
                        f"Revision conflict: expected '{expected_revision}', found '{current or '<none>'}'",
                    )

            # Write canonical payloads
            _write_canonical_payloads(
                self.config,
                season,
                snapshot.schedule,
                snapshot.decisions,
                export_context=snapshot.export_context,
                extra_evidence=extra_evidence,
            )

            # Record revision snapshot if history enabled
            if self.config.enable_revision_history:
                revision = _compute_revision(snapshot.schedule, snapshot.decisions)
                self._record_revision_snapshot(season, revision, snapshot)

            # Prune old history
            self._prune_history(season)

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

    def list_revisions(self, season: str) -> list[str]:
        """List all recorded revisions for season, newest first."""
        rev_dir = _revisions_dir(self.config, season)
        if not rev_dir.exists():
            return []
        revisions = []
        for path in rev_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rev = data.get("revision")
                if rev:
                    revisions.append((rev, data.get("created_at", "")))
            except (json.JSONDecodeError, OSError):
                continue
        revisions.sort(key=lambda x: x[1], reverse=True)
        return [r[0] for r in revisions]

    def load_at_revision(self, season: str, revision: str) -> CanonicalSeasonSnapshot | None:
        """Load canonical state at a specific revision."""
        path = _revision_snapshot_path(self.config, season, revision)
        data = _read_json(path)
        if data is None:
            return None
        return CanonicalSeasonSnapshot(
            season=data.get("season", season),
            schedule=data.get("schedule", {}),
            decisions=data.get("decisions", {}),
            export_context=data.get("export_context"),
        )

    def _record_revision_snapshot(self, season: str, revision: str, snapshot: CanonicalSeasonSnapshot) -> None:
        """Record a revision snapshot."""
        rev_dir = _revisions_dir(self.config, season)
        rev_dir.mkdir(parents=True, exist_ok=True)
        path = rev_dir / f"{revision}.json"
        data = {
            "revision": revision,
            "season": season,
            "schedule": snapshot.schedule,
            "decisions": snapshot.decisions,
            "export_context": snapshot.export_context,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "fingerprint": _compute_fingerprint(snapshot.schedule),
        }
        _atomic_write_json(path, data)

    def _prune_history(self, season: str) -> None:
        """Prune old revision snapshots beyond max_history_entries."""
        if self.config.max_history_entries <= 0:
            return
        revisions = self.list_revisions(season)
        if len(revisions) > self.config.max_history_entries:
            rev_dir = _revisions_dir(self.config, season)
            for rev in revisions[self.config.max_history_entries:]:
                (rev_dir / f"{rev}.json").unlink(missing_ok=True)

    def create_backup(self, season: str, *, label: str | None = None) -> str:
        """Create a recoverable backup of the current canonical state."""
        with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                from tournament_scheduler.application.ports.common import PortError, PortErrorCode
                raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state to backup for season '{season}'")

            schedule, decisions = payloads
            revision = _compute_revision(schedule, decisions)
            fingerprint = _compute_fingerprint(schedule)

            # Create content-addressed backup ID
            content = json.dumps({
                "schedule": schedule,
                "decisions": decisions,
            }, sort_keys=True).encode("utf-8")
            backup_id = hashlib.sha256(content).hexdigest()[:16]
            if label:
                backup_id = f"{backup_id}-{label}"

            backup_path = _backup_path(self.config, season, backup_id)
            if backup_path.exists():
                return backup_id

            backup_path.mkdir(parents=True, exist_ok=True)

            # Write backup manifest
            manifest = {
                "backup_id": backup_id,
                "season": season,
                "revision": revision,
                "fingerprint": fingerprint,
                "label": label,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "schema_version": 1,
            }
            _atomic_write_json(backup_path / "manifest.json", manifest)

            # Write canonical files
            _atomic_write_json(backup_path / "schedule.json", schedule)
            _atomic_write_json(backup_path / "decisions.json", decisions)

            export_path = _season_root(self.config, season) / "export_context.json"
            if export_path.exists():
                export_context = _read_json(export_path)
                if export_context:
                    _atomic_write_json(backup_path / "export_context.json", export_context)

            # Copy evidence archive if exists
            evidence_src = _season_root(self.config, season) / EVIDENCE_DIR_NAME
            if evidence_src.exists():
                shutil.copytree(evidence_src, backup_path / EVIDENCE_DIR_NAME, dirs_exist_ok=True)

            return backup_id

    def restore_backup(self, season: str, backup_id: str) -> None:
        """Restore canonical state from a backup."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
            backup_path = _backup_path(self.config, season, backup_id)
            if not backup_path.exists():
                raise PortError(PortErrorCode.NOT_FOUND, f"Backup '{backup_id}' not found for season '{season}'")

            manifest = _read_json(backup_path / "manifest.json")
            if manifest is None:
                raise LocalStoreBackupError(f"Backup '{backup_id}' has no manifest")

            # Verify backup integrity
            schedule = _read_json(backup_path / "schedule.json")
            decisions = _read_json(backup_path / "decisions.json")
            if schedule is None or decisions is None:
                raise LocalStoreBackupError(f"Backup '{backup_id}' is missing canonical files")

            # Verify content matches manifest
            content = json.dumps({"schedule": schedule, "decisions": decisions}, sort_keys=True).encode("utf-8")
            expected_id = hashlib.sha256(content).hexdigest()[:16]
            if not backup_id.startswith(expected_id):
                raise LocalStoreBackupError(f"Backup '{backup_id}' content does not match manifest")

            export_context = _read_json(backup_path / "export_context.json")

            # Write restored state
            _write_canonical_payloads(
                self.config,
                season,
                schedule,
                decisions,
                export_context=export_context,
            )

    def list_backups(self, season: str) -> list[Mapping[str, Any]]:
        """List all backups for season, newest first."""
        backup_dir = _backups_dir(self.config, season)
        if not backup_dir.exists():
            return []
        backups = []
        for child in backup_dir.iterdir():
            if not child.is_dir():
                continue
            manifest = _read_json(child / "manifest.json")
            if manifest:
                backups.append(manifest)
        backups.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return backups

    def projection(self, season: str, *, include: frozenset[str] | None = None) -> Mapping[str, Any]:
        """Return a read-only projection of the canonical state."""
        with _season_read_lock(self.config, season):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                from tournament_scheduler.application.ports.common import PortError, PortErrorCode
                raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")

            schedule, decisions = payloads
            export_context = None
            export_path = _season_root(self.config, season) / "export_context.json"
            if export_path.exists():
                export_context = _read_json(export_path)

            projection = {
                "season": season,
                "revision": _compute_revision(schedule, decisions),
                "fingerprint": _compute_fingerprint(schedule),
                "layout": detect_layout(_season_root(self.config, season)),
                "has_export_context": export_context is not None,
            }

            if include is None or "schedule" in include:
                projection["schedule"] = dict(schedule)
            if include is None or "decisions" in include:
                projection["decisions"] = dict(decisions)
            if include is None or "export_context" in include:
                projection["export_context"] = dict(export_context) if export_context else None

            return projection

    def migrate(self, season: str, *, target_layout: str) -> Mapping[str, Any]:
        """Migrate season to target layout."""
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode

        if target_layout not in (LAYOUT_MONOLITHIC, LAYOUT_PARTITIONED):
            raise PortError(PortErrorCode.UNAVAILABLE, f"Unknown target layout: {target_layout}")

        with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
            current_layout = detect_layout(_season_root(self.config, season))
            if current_layout == target_layout:
                return {"season": season, "layout": target_layout, "migrated": False}

            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state to migrate for season '{season}'")

            schedule, decisions = payloads
            export_path = _season_root(self.config, season) / "export_context.json"
            export_context = _read_json(export_path) if export_path.exists() else None
            revision = _compute_revision(schedule, decisions)

            # Create backup before migration
            self.create_backup(season, label=f"pre-migration-{current_layout}-to-{target_layout}")

            # Write with target layout
            _write_canonical_payloads(
                self.config,
                season,
                schedule,
                decisions,
                export_context=export_context,
                layout=target_layout,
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
        lock_file = _lock_path(self.config, season)
        lock_file.parent.mkdir(parents=True, exist_ok=True)

        if fcntl is None:  # pragma: no cover - Windows
            return True

        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            start = time.monotonic()
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    # Store fd for later release (simplified - in production use a lock registry)
                    self._lock_fds = getattr(self, "_lock_fds", {})
                    self._lock_fds[season] = fd
                    return True
                except BlockingIOError:
                    if time.monotonic() - start >= timeout:
                        os.close(fd)
                        return False
                    time.sleep(0.05)
        except Exception:
            os.close(fd)
            return False

    def release_lock(self, season: str) -> None:
        """Release exclusive write lock for season."""
        lock_fds = getattr(self, "_lock_fds", {})
        fd = lock_fds.pop(season, None)
        if fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def source_freshness(self, season: str) -> Mapping[str, Any]:
        """Return source/evidence freshness information for operate preflight."""
        with _season_read_lock(self.config, season):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                return {
                    "season": season,
                    "has_state": False,
                    "evidence_fresh": False,
                    "sources_fresh": False,
                    "reason": "no_canonical_state",
                }

            schedule, decisions = payloads
            revision = _compute_revision(schedule, decisions)
            fingerprint = _compute_fingerprint(schedule)

            # Check evidence archive freshness
            evidence_dir = _season_root(self.config, season) / EVIDENCE_DIR_NAME
            evidence_fresh = evidence_dir.exists() and any(evidence_dir.iterdir())

            # Check source freshness from decisions
            source_freshness = decisions.get("decisions", {}).get("source_freshness", {})
            sources_fresh = bool(source_freshness.get("all_fresh", False))

            return {
                "season": season,
                "has_state": True,
                "revision": revision,
                "fingerprint": fingerprint,
                "evidence_fresh": evidence_fresh,
                "sources_fresh": sources_fresh,
                "source_freshness_detail": source_freshness,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }

    def approvals_state(self, season: str) -> Mapping[str, Any]:
        """Return approvals/publication state for operate preflight."""
        with _season_read_lock(self.config, season):
            payloads = _load_canonical_payloads(self.config, season)
            if payloads is None:
                return {
                    "season": season,
                    "has_state": False,
                    "published": False,
                    "approved_tournaments": [],
                    "reason": "no_canonical_state",
                }

            _, decisions = payloads
            decisions_obj = decisions.get("decisions", {})

            # Check publication state
            season_lifecycle = decisions_obj.get("season_lifecycle", {})
            published = season_lifecycle.get("status") == "published"

            # Get approved tournaments
            approvals = decisions_obj.get("approvals", {})
            approved_tournaments = [
                tid for tid, approval in approvals.items()
                if approval.get("status") == "approved"
            ]

            return {
                "season": season,
                "has_state": True,
                "published": published,
                "season_lifecycle": season_lifecycle,
                "approved_tournaments": approved_tournaments,
                "approvals": approvals,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }


__all__ = [
    "LocalCanonicalSeasonStore",
    "LocalStoreError",
    "LocalStoreLockError",
    "LocalStoreBackupError",
    "LocalStoreMigrationError",
]