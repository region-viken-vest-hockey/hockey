"""Real held-writer observations at native and injected store boundaries."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.local_api_support import make_workspace
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore
from tournament_scheduler.infrastructure.store_factory import (
    make_git_store_adapter, make_legacy_store_adapter, make_local_store_adapter,
)


def make_store(root, backend):
    if backend in {"local", "local-outer"}:
        return make_local_store_adapter(LocalStoreConfig(data_root=root))
    if backend == "git":
        return make_git_store_adapter(root)
    if backend == "legacy":
        return make_legacy_store_adapter(root)
    return CanonicalSeasonStore(root)


@pytest.mark.parametrize("backend", ["native", "git", "legacy", "local", "local-outer"])
def test_readiness_refuses_real_process_holding_actual_writer_lock(tmp_path, backend):
    pytest.importorskip("fcntl")
    root = make_workspace(tmp_path) / "season"
    cwd = Path(__file__).resolve().parents[1]
    writer_code = '''
import sys
from pathlib import Path
from tests.test_store_writer_observation import make_store
from tournament_scheduler.infrastructure import canonical_season_store as native
from tournament_scheduler.infrastructure import local_canonical_season_store as local
store = make_store(Path(sys.argv[1]), sys.argv[2])
snapshot = store.load("2026-2027")
owner, name = ((local, "_write_canonical_payloads") if sys.argv[2] == "local-outer"
               else (native, "_write_season_state_locked"))
write = getattr(owner, name)
def hold(*args, **kwargs):
    print("held", flush=True)
    sys.stdin.readline()
    return write(*args, **kwargs)
setattr(owner, name, hold)
store.write(snapshot)
'''
    probe_code = '''
import json, sys
from pathlib import Path
from tests.test_store_writer_observation import make_store
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.local_api.readiness import LocalWorkspaceReadiness
root = Path(sys.argv[1])
store = make_store(root, sys.argv[2])
report = LocalWorkspaceReadiness(CanonicalSeasonService(store=store), "2026-2027", root).check()
print(json.dumps(report.to_dict()))
'''
    writer = subprocess.Popen([sys.executable, "-c", writer_code, str(root), backend],
                              cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    try:
        assert writer.stdout.readline().strip() == "held"
        # This probes the real native primitive separately from the local outer
        # lease: the two paths are intentionally distinct, not a naming defect.
        assert make_store(root, "native").writer_available("2026-2027") is (backend == "local-outer")
        probe = subprocess.run([sys.executable, "-c", probe_code, str(root), backend],
                               cwd=cwd, capture_output=True, text=True, timeout=5)
        assert probe.returncode == 0, probe.stderr
        report = json.loads(probe.stdout)
        assert report["status"] == "REVIEW_REQUIRED"
        assert report["reason_code"] == "writer_locked"
        assert report["workflow_version"] is None
    finally:
        if writer.poll() is None:
            writer.stdin.write("release\n")
            writer.stdin.flush()
        _, errors = writer.communicate(timeout=10)
    assert writer.returncode == 0, errors
    assert make_store(root, backend).writer_available("2026-2027") is True


def test_unknown_store_cannot_get_ready_from_a_guessed_lock_path(tmp_path):
    from types import SimpleNamespace
    from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
    from tournament_scheduler.local_api.readiness import LocalWorkspaceReadiness
    root = make_workspace(tmp_path) / "season"
    native = make_store(root, "native")
    unknown = SimpleNamespace(has_state=native.has_state, load=native.load, write=native.write)
    report = LocalWorkspaceReadiness(CanonicalSeasonService(store=unknown), "2026-2027", root).check()
    assert report.status.value == "REVIEW_REQUIRED" and report.reason_code.value == "writer_locked"


def test_unverifiable_native_lock_is_not_reported_available(tmp_path, monkeypatch):
    from tournament_scheduler.infrastructure import canonical_season_locking
    monkeypatch.setattr(canonical_season_locking, "fcntl", None)
    assert make_store(tmp_path, "native").writer_available("2026-2027") is False
