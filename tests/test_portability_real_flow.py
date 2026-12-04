"""Real Git-free flow for the portability gate: bundle -> Stage 3 plan -> local canonical store.

Unlike the synthetic-snapshot tests in ``test_portability_acceptance.py`` this drives
the production planner, promotion and canonical mutation services against the local
store, in an empty working directory with no Git on PATH and no GitHub credentials.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ports.common import PortError
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.input_adapters import LocalBundleAdapter, to_legacy_config
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot
from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.pipeline.stage3_planning import run as run_stage3
from tournament_scheduler.pipeline.state import PipelineState
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.testing.reviewed_export import write_reviewed_stage4_export

NOW = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
CLUBS = ["Kongsberg", "Skien", "Ringerike", "Tønsberg", "Frisk Asker", "Jar", "Sandefjord Penguins"]


def _bundle(root: Path) -> Path:
    root.mkdir()
    (root / "settings.csv").write_text(
        "felt,verdi\nstart_date,2026-09-01\nend_date,2027-03-31\nmax_hosting_days_per_month,4\n")
    (root / "age_groups.csv").write_text(
        "age_group,parallel_games,ice_time_minutes,deltakelser_per_lag_før_jul\nU10,2,120,2\n")
    (root / "teams.csv").write_text("club,label,age_group\n" + "".join(f"{c},{c} U10A,U10\n" for c in CLUBS))
    return root


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Empty non-Git cwd, no Git on PATH, no GitHub credentials, no repository season root."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("PATH", "")
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_REPOSITORY", "GIT_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("RVV_SEASON_ROOT", raising=False)
    assert not (work / "input.xlsx").exists() and not (work / "season").exists()
    return work


def _planned_store(work: Path):
    bundle = _bundle(work / "bundle")
    config = to_legacy_config(LocalBundleAdapter(bundle, clock=lambda: NOW).read())
    state = PipelineState(work / ".pipeline")
    plan = run_stage3(config, {}, state, datetime(2026, 9, 1), datetime(2027, 3, 31), today=date(2026, 8, 1))
    assert plan["plan"]["tournaments"], "the production planner must produce tournaments from the bundle"
    write_reviewed_stage4_export(state)
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=work / "store"))
    service = CanonicalSeasonService(store, write_gate=lambda: None)
    schedule, decisions = service.promote(work_dir=work / ".pipeline", actor="planner")
    return store, service, schedule["season"], schedule, decisions


def test_planner_promotion_inspection_edit_and_restart_without_git(isolated):
    store, service, season, schedule, decisions = _planned_store(isolated)
    revision = store.revision(season)
    assert revision == canonical_state_revision(schedule, decisions)
    tournaments = schedule["plan"]["tournaments"]
    assert not (isolated / "season").exists()  # nothing fell back to the repository layout

    # Inspect through the read-only application projection.
    report = service.approval_report(season)
    assert report["season"] == season

    # Approve: a safe edit that must survive later revisions and the restart.
    target = tournaments[0]["id"]
    service.approve_tournament(season=season, tournament_id=target, actor="planner", placement_locked=False)
    approved_revision = store.revision(season)
    assert approved_revision != revision

    # Dry-run is a no-write preview; the existing public compact verdict
    # projection (the same one the CLI renders for ``season move --dry-run``)
    # is authoritative: applicable True means the move may be applied, applicable
    # False means it is refused with a named blocker. Catch only the recognized
    # refusal type; never treat a generic SeasonStateError as an operational
    # refusal.
    from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run

    before = store.load(season)
    other = tournaments[1]
    admitted = None
    refusals = []
    # An admitted move and a refused move are both verified so refusal coverage is
    # deterministic rather than conditional (first admission no longer short-circuits).
    for day in ("2026-10-24", "2026-09-05"):
        summary = summarize_move_dry_run(
            service,
            season=season,
            tournament_id=other["id"],
            date=day,
            actor="planner",
            expected_revision=approved_revision,
        )
        verdict = summary["verdict"]
        if verdict["applicable"] is True:
            admitted = summary
        else:
            refusals.append((day, verdict))
    assert admitted is not None, f"no verified applicable move preview; refusals: {refusals}"
    # Refusal coverage is non-vacuous: every refusal is applicable False with a named operational blocker.
    assert refusals, "expected at least one refused move preview"
    for _day, verdict in refusals:
        assert verdict["applicable"] is False
        assert verdict["blockers"], f"refusal on {_day} has no named blocker"
    # Preview must not install state: revision, full snapshot and history unchanged.
    assert store.revision(season) == approved_revision
    after = store.load(season)
    assert after.schedule == before.schedule
    assert after.decisions == before.decisions
    assert store.list_revisions(season) == [approved_revision, revision]

    # Restart: a fresh store/service sees the identical aggregate, revision and history.
    reopened = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=isolated / "store"))
    assert reopened.revision(season) == approved_revision
    assert reopened.load(season).decisions["decisions"][target]["status"] == "approved"
    assert approved_revision in reopened.list_revisions(season)
    assert revision in reopened.list_revisions(season)


def test_two_processes_race_for_nonexistent_lease(isolated):
    """Two synchronized processes racing for an initially nonexistent lease file:
    exactly one acquires it while the other is refused immediately (no queued
    blocking); the winner holds the lock until the contender has completed
    acquisition and written its outcome marker (not merely a pre-attempt
    marker), then releases; a fresh acquirer then wins. Nothing is held by
    the parent."""
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=isolated / "store"))
    # Nothing is held by the parent: the two subprocesses race for the lease.
    template = (
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "from tournament_scheduler.application.ports.store_config import LocalStoreConfig\n"
        "from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore\n"
        f"root = {str(isolated / 'store')!r}\n"
        "role, other = {role!r}, {other!r}\n"
        "store_dir = Path(root)\n"
        "ready = store_dir / f\".ready-{role}\"\n"
        "other_ready = store_dir / f\".ready-{other}\"\n"
        "outcome = store_dir / f\".outcome-{role}\"\n"
        "other_outcome = store_dir / f\".outcome-{other}\"\n"
        "ready.touch()\n"
        "deadline = time.time() + 10\n"
        "while not other_ready.exists() and time.time() < deadline:\n"
        "    time.sleep(0.005)\n"
        "s = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=root))\n"
        "rc = 0 if s.acquire_lock('2026-2027', timeout=0) else 3\n"
        "outcome.write_text(str(rc))  # write outcome before any waiting\n"
        "if rc == 0:\n"
        "    # Winner: hold the lock until the contender has completed acquisition\n"
        "    # and written its outcome marker. Since the winner still holds the\n"
        "    # lock, the contender's acquire has already been refused (rc==3);\n"
        "    # waiting for a pre-attempt marker could let the winner exit while\n"
        "    # the contender is descheduled, permitting sequential [0, 0].\n"
        "    deadline2 = time.time() + 10\n"
        "    while not other_outcome.exists() and time.time() < deadline2:\n"
        "        time.sleep(0.005)\n"
        "sys.exit(rc)\n"
    )
    code_a = template.format(role="A", other="B")
    code_b = template.format(role="B", other="A")
    repo = Path(__file__).resolve().parents[1]
    env = {"PATH": "", "PYTHONPATH": str(repo)}
    p1 = subprocess.Popen([os.sys.executable, "-c", code_a], env=env, cwd=isolated)
    p2 = subprocess.Popen([os.sys.executable, "-c", code_b], env=env, cwd=isolated)
    outcomes = sorted([p1.wait(timeout=30), p2.wait(timeout=30)])
    assert outcomes == [0, 3]  # exactly one winner, one refusal, never [0, 0]
    # Release (both processes exited, fds dropped): a fresh acquirer wins.
    free = subprocess.run([os.sys.executable, "-c", code_a], env=env, cwd=isolated, timeout=30)
    assert free.returncode == 0


def test_unlocked_move_requires_explicit_unapprove_preview(isolated):
    """A locked tournament's dry-run preview signals that an explicit unapprove
    is required before the move can be applied; the apply itself raises."""
    store, service, season, schedule, decisions = _planned_store(isolated)
    target = schedule["plan"]["tournaments"][0]["id"]
    service.approve_tournament(season=season, tournament_id=target, actor="planner", placement_locked=True)
    summary = summarize_move_dry_run(
        service,
        season=season,
        tournament_id=target,
        date="2026-10-24",
        actor="planner",
        expected_revision=store.revision(season),
    )
    verdict = summary["verdict"]
    assert verdict["applicable"] is False
    assert "would_require_unapprove_first" in verdict["blockers"]
    # The public compact verdict and the raw preview agree on the lock.
    raw = service.move_tournament(season=season, tournament_id=target, date="2026-10-24",
                                  actor="planner", dry_run=True,
                                  expected_revision=store.revision(season))
    assert raw["move_preview"]["requires_unapprove"] is True
    # The corresponding apply must refuse, not silently move a locked placement.
    with pytest.raises(SeasonStateError):
        service.move_tournament(season=season, tournament_id=target, date="2026-10-24",
                                actor="planner", dry_run=False, expected_revision=store.revision(season))


def test_operational_refusal_has_named_blocker(isolated):
    """Deterministic operational refusal through the public compact verdict,
    separate from the explicit-unapprove case."""
    store, service, season, schedule, _decisions = _planned_store(isolated)
    other = schedule["plan"]["tournaments"][1]["id"]
    target_date = schedule["plan"]["tournaments"][0]["date"]
    before = store.revision(season)
    summary = summarize_move_dry_run(
        service,
        season=season,
        tournament_id=other,
        date=target_date,
        actor="planner",
        expected_revision=before,
    )
    verdict = summary["verdict"]
    assert verdict["applicable"] is False
    assert verdict["status"] == "blocked"
    assert verdict["blockers"], "operational refusal must name a blocker"
    # Exact, named operational blocker: moving onto another tournament's date
    # is rejected by the schedule-acceptability gate.
    assert "schedule_acceptable" in verdict["blockers"]
    # The verdict stays a preview: revision unchanged.
    assert store.revision(season) == before


def test_stale_expected_revision_is_rejected_without_writing(isolated):
    store, service, season, _, _ = _planned_store(isolated)
    current = store.revision(season)
    snapshot = store.load(season)
    with pytest.raises(PortError) as exc:
        store.write(snapshot, expected_revision="not-the-current-revision")
    assert exc.value.code.value == "revision_conflict"
    assert store.revision(season) == current


def test_crash_after_install_is_reported_committed_and_state_reloads(isolated, monkeypatch):
    from tournament_scheduler.infrastructure.canonical_season_store import CanonicalCommitDurabilityError
    store, service, season, schedule, decisions = _planned_store(isolated)
    revision = store.revision(season)
    changed = json.loads(json.dumps(decisions))
    changed["decisions"][schedule["plan"]["tournaments"][0]["id"]]["note"] = "crash probe"
    snapshot = CanonicalSeasonSnapshot(season=season, schedule=schedule, decisions=changed)

    def crash(*_a, **_k):
        raise OSError("simulated crash while finalizing history")

    monkeypatch.setattr(store, "_record_revision_snapshot", crash)
    with pytest.raises(CanonicalCommitDurabilityError):
        store.write(snapshot, expected_revision=revision)
    monkeypatch.undo()
    # Installed state is authoritative and complete; a fresh process loads it unharmed.
    reopened = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=isolated / "store"))
    loaded = reopened.load(season)
    assert loaded.decisions["decisions"][schedule["plan"]["tournaments"][0]["id"]]["note"] == "crash probe"
    assert not list((isolated / "store").glob("*.tmp")) and not list((isolated / "store").glob(".*.tmp"))


@pytest.mark.parametrize("season", ["../escape", "a/b", "..", "", "c:\\x", "/abs"])
def test_path_traversal_is_rejected_for_every_store_operation(isolated, season):
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=isolated / "store"))
    snapshot = CanonicalSeasonSnapshot(season=season, schedule={"schema_version": 1}, decisions={"schema_version": 1})
    for call in (lambda: store.load(season), lambda: store.has_state(season),
                 lambda: store.write(snapshot, require_absent=True),
                 lambda: store.list_revisions(season), lambda: store.acquire_lock(season, timeout=0)):
        with pytest.raises(PortError):
            call()
    assert not (isolated / "escape").exists() and sorted(p.name for p in isolated.iterdir()) == ["store"]


def test_simultaneous_processes_cannot_both_hold_the_writer_lease(isolated):
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=isolated / "store"))
    # The parent holds the lease before the competing process is launched, so
    # the subprocess must be refused immediately, not queued silently.
    assert store.acquire_lock("2026-2027", timeout=0) is True
    try:
        code = (
            "from tournament_scheduler.application.ports.store_config import LocalStoreConfig\n"
            "from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore\n"
            "import sys\n"
            f"s = LocalCanonicalSeasonStore(LocalStoreConfig(data_root={str(isolated / 'store')!r}))\n"
            "sys.exit(0 if s.acquire_lock('2026-2027', timeout=0) else 3)\n"
        )
        repo = Path(__file__).resolve().parents[1]
        env = {"PATH": "", "PYTHONPATH": str(repo)}
        held = subprocess.run([os.sys.executable, "-c", code], env=env, cwd=isolated, timeout=30)
        assert held.returncode == 3, held.returncode  # competing acquirer refused
    finally:
        store.release_lock("2026-2027")
    free = subprocess.run([os.sys.executable, "-c", code], env={"PATH": "", "PYTHONPATH": str(repo)}, cwd=isolated, timeout=30)
    assert free.returncode == 0  # lease released, a fresh acquirer succeeds


def test_corrupt_manifest_and_wrong_version_snapshot_fail_closed(isolated):
    store, _, season, _, _ = _planned_store(isolated)
    revision = store.revision(season)
    from tournament_scheduler.infrastructure.local_store_support import _revision_snapshot_path
    config = store.config
    _revision_snapshot_path(config, season, revision).write_text("{not json")
    assert store.load_at_revision(season, revision) is None  # history corruption is never served
    manifest = Path(config.data_root) / "store_manifest.json"
    data = json.loads(manifest.read_text())
    data["schema_version"] = 99
    manifest.write_text(json.dumps(data))
    with pytest.raises(PortError) as exc:
        LocalCanonicalSeasonStore(config)
    assert exc.value.code.value == "schema_incompatible"
    assert json.loads(manifest.read_text())["schema_version"] == 99  # never silently rewritten


def test_manual_source_store_and_instance_lock_are_portable(isolated, monkeypatch):
    """Locking uses the shared portable primitive, not an unconditional POSIX-only import."""
    import tournament_scheduler.infrastructure.ice_time.manual as manual
    import tournament_scheduler.local_api.instance as instance
    for module in (manual, instance):
        assert not hasattr(module, "fcntl")
    inst = instance.WorkspaceInstance(isolated)
    inst.acquire()
    with pytest.raises(instance.InstanceRunningError):
        instance.WorkspaceInstance(isolated).acquire()
    inst.publish(1234, "tok")
    assert inst.bootstrap_file.read_text() == "tok"
    inst.release()
    again = instance.WorkspaceInstance(isolated)
    again.acquire()
    again.release()


def test_workspace_instance_release_releases_lease_even_when_cleanup_fails(isolated, monkeypatch):
    """P1-02 regression: bootstrap cleanup failure must not leave the lease held.

    release() runs bootstrap cleanup first but guarantees the descriptor is
    released in finally, so a fresh instance can acquire afterwards.
    """
    import pathlib
    import tournament_scheduler.local_api.instance as instance

    inst = instance.WorkspaceInstance(isolated)
    inst.acquire()
    target = inst.bootstrap_file
    real_unlink = pathlib.Path.unlink

    def denying_unlink(self, *a, **k):
        if self == target:
            raise OSError("cleanup failed")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "unlink", denying_unlink)
    with pytest.raises(OSError, match="cleanup failed"):
        inst.release()
    monkeypatch.undo()
    # Lock still released despite the cleanup failure.
    again = instance.WorkspaceInstance(isolated)
    again.acquire()
    again.release()
