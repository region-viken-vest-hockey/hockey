"""Complete, content-verified aggregate backups shared by explicit adapters.

Backups are distinct from schedule-only revision and decision-compaction archives.
The native writer still owns CAS, installation, evidence validation and recovery.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from tournament_scheduler.season.state import canonical_state_revision
from .canonical_season_layout import MONOLITHIC_DECISIONS_FILE_NAME
from .canonical_season_store import EVIDENCE_DIR_NAME
from .local_store_io import _atomic_write_json, _read_json, _fsync_directory
from .local_store_locking import _season_write_lock
from .local_store_payloads import _write_canonical_payloads
from .local_store_support import LocalStoreBackupError, _backup_path, _backups_dir, _season_root


def _evidence_files(directory: Path) -> dict[str, bytes]:
    evidence = directory / EVIDENCE_DIR_NAME
    if evidence.is_symlink():
        raise LocalStoreBackupError("Backup evidence cannot be a symlink")
    result = {}
    if evidence.exists():
        for path in sorted(evidence.rglob("*")):
            if path.is_symlink():
                raise LocalStoreBackupError("Backup evidence cannot contain symlinks")
            if path.is_file():
                result[path.relative_to(directory).as_posix()] = path.read_bytes()
    return result


def _json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())}


def create_backup(self, season: str, *, label: str | None = None) -> str:
    with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
        return _create_backup_unlocked(self, season, label=label)


def _create_backup_unlocked(self, season: str, *, label: str | None = None) -> str:
    _season_root(self.config, season)
    snapshot = self._store.load(season)
    files = {"schedule.json": _json_bytes(snapshot.schedule),
             MONOLITHIC_DECISIONS_FILE_NAME: _json_bytes(snapshot.decisions)}
    if snapshot.export_context is not None:
        files["export_context.json"] = _json_bytes(snapshot.export_context)
    files.update(_evidence_files(_season_root(self.config, season)))
    hashes = _hashes(files)
    backup_id = hashlib.sha256(_json_bytes(hashes)).hexdigest()[:16]
    # Labels are metadata, not filesystem identifiers.
    path = _backup_path(self.config, season, backup_id)
    if path.exists():
        _verified_files(path, season, backup_id)
        # Finalize a retry after installation succeeded but parent fsync failed.
        _fsync_directory(path.parent)
        return backup_id
    path.parent.mkdir(parents=True, exist_ok=True)
    # Persist newly created archive/season directory entries as well as the
    # eventual final entry; fsync of the season alone cannot persist its parent.
    _fsync_directory(path.parent.parent)
    _fsync_directory(path.parent.parent.parent)
    staging = Path(tempfile.mkdtemp(prefix=f".pending-{backup_id}-", dir=path.parent))
    try:
        for name, content in files.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            with target.open("rb") as handle:
                os.fsync(handle.fileno())
        for directory in sorted((p for p in staging.rglob("*") if p.is_dir()), reverse=True):
            _fsync_directory(directory)
        _atomic_write_json(staging / "manifest.json", {
            "backup_id": backup_id, "season": season, "schema_version": 1,
            "revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
            "fingerprint": snapshot.tournament_fingerprint, "label": label, "files": hashes,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        _fsync_directory(staging)
        _verified_files(staging, season, backup_id)
        os.replace(staging, path)
        _fsync_directory(path.parent)
        return backup_id
    finally:
        # A real process crash may leave an unpublished hidden sibling; it is
        # never listed or used as the content-addressed destination on retry.
        shutil.rmtree(staging, ignore_errors=True)


def _verified_files(path: Path, season: str, backup_id: str) -> dict[str, bytes]:
    manifest = _read_json(path / "manifest.json")
    if not manifest or manifest.get("season") != season or manifest.get("backup_id") != backup_id:
        raise LocalStoreBackupError("Backup manifest is missing or incompatible")
    names = manifest.get("files")
    if not isinstance(names, dict) or not names:
        raise LocalStoreBackupError("Backup content hashes are unavailable")
    files = {}
    for name in names:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name:
            raise LocalStoreBackupError("Unsafe backup payload path")
        target = path / relative
        if any(parent.is_symlink() for parent in [target, *target.parents] if parent != path.parent):
            raise LocalStoreBackupError("Backup payload cannot be a symlink")
        try:
            files[name] = target.read_bytes()
        except OSError as exc:
            raise LocalStoreBackupError("Backup payload is missing or unreadable") from exc
    if _hashes(files) != names or hashlib.sha256(_json_bytes(names)).hexdigest()[:16] != backup_id:
        raise LocalStoreBackupError("Backup payload content does not match its hashes")
    return files


def restore_backup(self, season: str, backup_id: str) -> None:
    """Restore aggregate references/context, retaining the immutable live archive.

    Later archive entries remain unreferenced unless the restored aggregate names
    them. Identical evidence paths must have identical bytes; the native writer
    rejects collisions before installation. CAS and all restored files share one
    native atomic commit; no caller-side evidence copying or archive deletion.
    """
    with _season_write_lock(self.config, season, timeout=self.config.lock_timeout):
        path = _backup_path(self.config, season, backup_id)
        if not path.exists():
            raise PortError(PortErrorCode.NOT_FOUND, "Backup does not exist")
        files = _verified_files(path, season, backup_id)
        try:
            schedule = json.loads(files["schedule.json"])
            decisions = json.loads(files[MONOLITHIC_DECISIONS_FILE_NAME])
            context = json.loads(files["export_context.json"]) if "export_context.json" in files else None
        except (KeyError, ValueError) as exc:
            raise LocalStoreBackupError("Backup canonical payload is invalid") from exc
        present = self._store.has_state(season)
        current = self._store.load(season) if present else None
        expected = canonical_state_revision(current.schedule, current.decisions) if current else None
        _write_canonical_payloads(
            self.config, season, schedule, decisions, export_context=context,
            expected_revision=expected, require_absent=not present,
            extra_evidence={name: data for name, data in files.items()
                            if name.startswith(EVIDENCE_DIR_NAME + "/")},
        )


def list_backups(self, season: str) -> list[dict]:
    directory = _backups_dir(self.config, season)
    if not directory.exists():
        return []
    manifests = [_read_json(path / "manifest.json") for path in directory.iterdir()
                 if path.is_dir() and not path.name.startswith(".")]
    return sorted((m for m in manifests if m), key=lambda m: m.get("created_at", ""), reverse=True)
