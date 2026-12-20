"""Hermetic regression tests for the shared operate repository-freshness gate."""
from __future__ import annotations

import importlib.util
from functools import partial
from pathlib import Path
import subprocess


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "operate-preflight.py"
spec = importlib.util.spec_from_file_location("rvv_operate_preflight", SCRIPT)
assert spec is not None and spec.loader is not None
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


def test_local_preflight_uses_shared_readiness_and_never_git(tmp_path, monkeypatch):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    from tournament_scheduler.season.state import compute_canonical_state_revision
    from tests.test_planning_io_ports import _snapshot

    def no_git(*args, **kwargs):
        raise AssertionError("local readiness must not run Git")

    monkeypatch.setattr(preflight, "_git", no_git)
    root = tmp_path / "workspace"
    snapshot = _snapshot("local")
    snapshot.decisions["canonical_state_revision"] = compute_canonical_state_revision(snapshot.schedule, snapshot.decisions)
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=root, layout="monolithic"))
    store.write(snapshot)
    report = preflight.prepare_local(root, snapshot.season)
    assert report["status"] == "READY", report
    assert report["workflow_version"] and report["canonical_revision"] == store.revision(snapshot.season)
    assert store.acquire_lock(snapshot.season, timeout=0)
    try:
        blocked = preflight.prepare_local(root, snapshot.season)
        assert blocked["status"] == "REVIEW_REQUIRED"
        assert blocked["reason_code"] == "writer_locked"
    finally:
        store.release_lock(snapshot.season)
    snapshot.decisions["evidence_stale"] = True
    store.write(snapshot)
    assert preflight.prepare_local(root, snapshot.season)["reason_code"] == "evidence_stale"


def test_local_preflight_refuses_missing_store_without_creating_one(tmp_path):
    root = tmp_path / "missing"
    report = preflight.prepare_local(root, "2026-2027")
    assert report["status"] == "REVIEW_REQUIRED" and report["workflow_version"] is None
    assert not root.exists()


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _repositories(tmp_path: Path) -> tuple[Path, Path, Path]:
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    checkout = tmp_path / "checkout"
    _git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    _git(tmp_path, "clone", str(origin), str(seed))
    _git(seed, "config", "user.name", "Test Operator")
    _git(seed, "config", "user.email", "operator@example.invalid")
    (seed / "workflow.txt").write_text("old contract\n", encoding="utf-8")
    _git(seed, "add", "workflow.txt")
    _git(seed, "commit", "-m", "initial workflow")
    _git(seed, "push", "origin", "main")
    _git(tmp_path, "clone", str(origin), str(checkout))
    return origin, seed, checkout


def _advance_origin(seed: Path, value: str = "fixed contract\n") -> str:
    (seed / "workflow.txt").write_text(value, encoding="utf-8")
    _git(seed, "add", "workflow.txt")
    _git(seed, "commit", "-m", "fix workflow contract")
    _git(seed, "push", "origin", "main")
    return _git(seed, "rev-parse", "HEAD")


def test_preflight_fetches_advanced_origin_and_records_executed_contract(tmp_path: Path) -> None:
    _origin, seed, checkout = _repositories(tmp_path)
    old_head = _git(checkout, "rev-parse", "HEAD")
    fixed_head = _advance_origin(seed)

    report = preflight.prepare(checkout)

    assert report["status"] == "READY"
    assert report["branch"] == "main"
    assert report["local_head_before"] == old_head
    assert report["local_head"] == fixed_head
    assert report["origin_main"] == fixed_head
    assert report["refresh_performed"] is True
    assert report["update_performed"] is True
    assert report["workflow_commit"] == fixed_head
    assert report["workflow_version"] == fixed_head
    assert report["reason_code"] == "ready_current"
    assert report["backend"] == "git"
    assert report["reason"] == (
        "Local main is tracked-clean and equals the freshly fetched origin/main."
    )
    assert (checkout / "workflow.txt").read_text(encoding="utf-8") == "fixed contract\n"


def test_preflight_preserves_untracked_artifact_while_fast_forwarding(tmp_path: Path) -> None:
    _origin, seed, checkout = _repositories(tmp_path)
    fixed_head = _advance_origin(seed)
    artifact = checkout / "local-operator-artifact.txt"
    artifact_contents = "must survive\n"
    artifact.write_text(artifact_contents, encoding="utf-8")

    report = preflight.prepare(checkout)

    assert report["status"] == "READY"
    assert report["update_performed"] is True
    assert report["local_head"] == fixed_head
    assert report["workflow_commit"] == fixed_head
    assert artifact.read_text(encoding="utf-8") == artifact_contents
    assert _git(checkout, "status", "--porcelain") == "?? local-operator-artifact.txt"


def test_preflight_refuses_stale_dirty_main_without_discarding_work(tmp_path: Path) -> None:
    _origin, seed, checkout = _repositories(tmp_path)
    old_head = _git(checkout, "rev-parse", "HEAD")
    fixed_head = _advance_origin(seed)
    local_contents = "local uncommitted work\n"
    (checkout / "workflow.txt").write_text(local_contents, encoding="utf-8")

    report = preflight.prepare(checkout)

    assert report["status"] == "REVIEW_REQUIRED"
    assert report["refresh_performed"] is True
    assert report["update_performed"] is False
    assert report["local_head"] == old_head
    assert report["origin_main"] == fixed_head
    assert report["workflow_commit"] is None
    assert "dirty" in report["reason"]
    assert report["reason_code"] == "local_changes"
    assert report["workflow_version"] is None
    assert _git(checkout, "rev-parse", "HEAD") == old_head
    assert (checkout / "workflow.txt").read_text(encoding="utf-8") == local_contents


def test_preflight_after_reviewed_calendar_refresh_commit(tmp_path: Path, monkeypatch) -> None:
    from tests.test_refresh_calendar_evidence import _patch_refresh_inputs, _promote
    from tournament_scheduler.application.canonical_season.store_facade import (
        booking_status_report,
        refresh_calendars,
    )

    _origin, seed, checkout = _repositories(tmp_path)
    season = "2026-2027"
    club = "Kongsberg"
    _promote(seed, host_club=club)
    season_path = f"season/{season}"
    _git(seed, "add", "--", season_path)
    _git(seed, "commit", "-m", "Promote test baseline")
    _git(seed, "push", "origin", "main")
    initial = preflight.prepare(checkout)
    assert initial["status"] == "READY", initial

    _patch_refresh_inputs(monkeypatch, busy=True, club=club, source_name=club)
    root = checkout / "season"
    booking_status = partial(booking_status_report, season=season, root=root, host_club=club)
    refresh = partial(refresh_calendars, season=season, root=root, club=club, actor="Test Operator")
    before = booking_status()
    preview = refresh(dry_run=True)
    assert preview["changed"] is True
    assert _git(checkout, "status", "--porcelain", "--", season_path) == ""
    assert booking_status()["canonical_state_revision"] == before["canonical_state_revision"]

    refreshed = refresh()
    recheck = booking_status()
    assert recheck["canonical_state_revision"] != before["canonical_state_revision"]
    assert recheck["canonical_state_revision"] == refreshed["canonical_state_revision"]
    assert before["tournaments"][0]["interval_comparison"]["status"] == "no_observed_interval"
    assert recheck["tournaments"][0]["interval_comparison"]["status"] == "matches"
    dirty = preflight.prepare(checkout)
    assert dirty["status"] == "REVIEW_REQUIRED"
    assert dirty["reason_code"] == "local_changes"
    assert dirty["workflow_version"] is None

    _git(checkout, "switch", "-c", "calendar-refresh")
    _git(checkout, "add", "--", season_path)
    snapshot_path = f"{season_path}/{refreshed['previous_snapshot']['path']}"
    added = _git(checkout, "diff", "--cached", "--name-only", "--diff-filter=A").splitlines()
    # Evidence is content-chunked, so a refresh adds the snapshot manifest plus chunk files.
    assert snapshot_path in added
    assert all(path.startswith(f"{season_path}/evidence/calendar/") for path in added)
    _git(
        checkout, "-c", "user.name=Test Operator", "-c", "user.email=operator@example.invalid",
        "commit", "-m", "Record scoped calendar refresh",
    )
    refresh_head = _git(checkout, "rev-parse", "HEAD")
    assert preflight.prepare(checkout)["reason_code"] == "not_on_default_line"
    _git(checkout, "push", "origin", "calendar-refresh")
    _git(checkout, "switch", "main")

    # Model a maintainer landing the reviewed commit on the authoritative remote.
    _git(seed, "fetch", "origin", "calendar-refresh")
    _git(seed, "merge", "--ff-only", "FETCH_HEAD")
    _git(seed, "push", "origin", "main")
    ready = preflight.prepare(checkout)
    assert ready["status"] == "READY", ready
    assert ready["update_performed"] is True
    assert ready["workflow_version"] == refresh_head
    assert _git(checkout, "status", "--porcelain", "--", season_path) == ""
    assert booking_status()["canonical_state_revision"] == recheck["canonical_state_revision"]
