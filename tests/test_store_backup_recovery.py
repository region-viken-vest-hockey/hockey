"""Backup recovery at the explicit adapter facade, never against live state."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tournament_scheduler.application.ports.common import PortError
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot
from tournament_scheduler.infrastructure.store_factory import make_git_store_adapter, make_local_store_adapter

SEASON = "2026-2027"


def adapter(root, backend):
    return (make_git_store_adapter(root) if backend == "git" else
            make_local_store_adapter(LocalStoreConfig(data_root=root, layout="monolithic")))


def snapshot(revision):
    return CanonicalSeasonSnapshot(
        SEASON, {"schema_version": 1, "plan": {"tournaments": []}},
        {"schema_version": 1, "canonical_state_revision": revision,
         "decisions": {}, "history": [{"evidence_path": f"evidence/{revision}.json"}]},
        {"review": revision},
    )


@pytest.mark.parametrize("backend", ["local", "git"])
def test_backup_survives_process_crash_during_construction_and_identical_retry(tmp_path, backend):
    store = adapter(tmp_path, backend)
    store.write(snapshot("reviewed"), extra_evidence={"evidence/reviewed.json": b"reviewed bytes"})
    child = '''
import os, sys
from pathlib import Path
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.store_factory import make_git_store_adapter, make_local_store_adapter
root, backend = Path(sys.argv[1]), sys.argv[2]
store = (make_git_store_adapter(root) if backend == "git" else
         make_local_store_adapter(LocalStoreConfig(data_root=root, layout="monolithic")))
write = Path.write_bytes
def crash(path, content):
    result = write(path, content)
    if path.name == "schedule.json":
        os._exit(23)
    return result
Path.write_bytes = crash
store.create_backup("2026-2027")
'''
    done = subprocess.run([sys.executable, "-c", child, str(tmp_path), backend],
                          cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20)
    assert done.returncode == 23, done.stderr.decode()
    assert store.list_backups(SEASON) == []
    backup_id = store.create_backup(SEASON)
    assert [record["backup_id"] for record in store.list_backups(SEASON)] == [backup_id]
    assert store.create_backup(SEASON) == backup_id
    store.write(snapshot("later"), extra_evidence={"evidence/later.json": b"later bytes"})
    store.restore_backup(SEASON, backup_id)
    assert store.load(SEASON) == snapshot("reviewed")


@pytest.mark.parametrize("backend", ["local", "git"])
def test_backup_is_verified_before_publication_and_publish_failure_is_retryable(tmp_path, backend, monkeypatch):
    from tournament_scheduler.infrastructure import store_backups
    store = adapter(tmp_path, backend)
    store.write(snapshot("reviewed"))
    replace = store_backups.os.replace
    synced = []
    fsync = store_backups._fsync_directory
    def record_sync(path):
        synced.append(Path(path))
        return fsync(path)
    monkeypatch.setattr(store_backups, "_fsync_directory", record_sync)
    def fail_publish(source, target):
        if Path(source).is_dir():
            assert store.list_backups(SEASON) == []
            assert store_backups._verified_files(Path(source), SEASON, Path(target).name)
            assert Path(source) in synced
            assert tmp_path / ".store-backups" in synced and tmp_path in synced
            raise OSError("injected publication failure")
        return replace(source, target)
    monkeypatch.setattr(store_backups.os, "replace", fail_publish)
    with pytest.raises(OSError, match="publication failure"):
        store.create_backup(SEASON)
    assert store.list_backups(SEASON) == []
    monkeypatch.undo()
    backup_id = store.create_backup(SEASON)
    assert store.list_backups(SEASON)[0]["backup_id"] == backup_id


@pytest.mark.parametrize("backend", ["local", "git"])
def test_backup_retry_finalizes_installed_directory_after_parent_fsync_failure(tmp_path, backend, monkeypatch):
    from tournament_scheduler.infrastructure import store_backups
    store = adapter(tmp_path, backend)
    store.write(snapshot("reviewed"))
    fsync = store_backups._fsync_directory
    attempts = []
    def fail_once(path):
        if path.name == SEASON and path.parent.name == ".store-backups":
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError("injected parent fsync failure")
        return fsync(path)
    monkeypatch.setattr(store_backups, "_fsync_directory", fail_once)
    with pytest.raises(OSError, match="parent fsync failure"):
        store.create_backup(SEASON)
    records = store.list_backups(SEASON)
    assert len(records) == 1
    assert store.create_backup(SEASON) == records[0]["backup_id"]
    assert len(attempts) == 2
    assert store.load(SEASON) == snapshot("reviewed")


@pytest.mark.parametrize("backend", ["local", "git"])
def test_restore_retains_immutable_archive_but_restores_only_backup_references(tmp_path, backend):
    store = adapter(tmp_path, backend)
    before = snapshot("reviewed")
    store.write(before, extra_evidence={"evidence/reviewed.json": b"reviewed bytes"})
    backup_id = store.create_backup(SEASON)
    store.write(snapshot("later"), extra_evidence={"evidence/later.json": b"later bytes"})
    store.restore_backup(SEASON, backup_id)
    assert store.load(SEASON) == before
    assert (tmp_path / SEASON / "evidence/reviewed.json").read_bytes() == b"reviewed bytes"
    assert (tmp_path / SEASON / "evidence/later.json").read_bytes() == b"later bytes"
    # Retention does not import later canonical references into the restored state.
    assert store.load(SEASON).decisions["history"] == [{"evidence_path": "evidence/reviewed.json"}]


@pytest.mark.parametrize("backend", ["local", "git"])
def test_restore_evidence_collision_is_atomic_no_write_rejection(tmp_path, backend):
    store = adapter(tmp_path, backend)
    store.write(snapshot("reviewed"), extra_evidence={"evidence/reviewed.json": b"reviewed bytes"})
    backup_id = store.create_backup(SEASON)
    later = snapshot("later")
    store.write(later, extra_evidence={"evidence/later.json": b"later bytes"})
    # Simulate an externally corrupted immutable artifact: restore cannot overwrite
    # the live archive through a backup or claim that contradictory bytes are safe.
    evidence = tmp_path / SEASON / "evidence/reviewed.json"
    evidence.write_bytes(b"contradictory bytes")
    with pytest.raises(PortError):
        store.restore_backup(SEASON, backup_id)
    assert store.load(SEASON) == later
    assert evidence.read_bytes() == b"contradictory bytes"
    assert (tmp_path / SEASON / "evidence/later.json").read_bytes() == b"later bytes"


@pytest.mark.parametrize("backend", ["local", "git"])
def test_restore_refuses_native_writer_interleaving_without_losing_new_state(tmp_path, backend, monkeypatch):
    from tournament_scheduler.infrastructure import store_backups
    from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, CanonicalRevisionConflictError
    store = adapter(tmp_path, backend)
    store.write(snapshot("reviewed"))
    backup_id = store.create_backup(SEASON)
    store.write(snapshot("later"))
    write = store_backups._write_canonical_payloads
    def interleave(*args, **kwargs):
        CanonicalSeasonStore(tmp_path).write(snapshot("concurrent"))
        return write(*args, **kwargs)
    monkeypatch.setattr(store_backups, "_write_canonical_payloads", interleave)
    with pytest.raises(CanonicalRevisionConflictError):
        store.restore_backup(SEASON, backup_id)
    assert store.load(SEASON) == snapshot("concurrent")
