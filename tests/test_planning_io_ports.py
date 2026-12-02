"""Contract tests for the versioned planning I/O ports (ADR 0009)."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tournament_scheduler.application.ports.common import (
    PORT_CONTRACT_VERSION,
    PortCapabilities,
    PortError,
    PortErrorCode,
    SchemaCompatibility,
    SourceKind,
    SourceRef,
)
from tournament_scheduler.application.ports.delivery import (
    DestinationKind,
    ExportArtifact,
    ExportBundle,
    PublishIntent,
)
from tournament_scheduler.application.ports.ice_time import (
    AllocationWindow,
    AssertionTrust,
    BookingAssertion,
    Completeness,
    SourceCoverage,
    SourceScope,
    WindowKind,
)
from tournament_scheduler.application.ports.readiness import (
    ReadinessReason,
    ReadinessReport,
    ReadinessStatus,
)
from tournament_scheduler.application.ports.store import CanonicalStorePort
import tournament_scheduler.infrastructure.canonical_season_store as store_module
from tournament_scheduler.infrastructure import (
    CanonicalRevisionConflictError,
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
    LegacyCanonicalSeasonStore,
    SeasonStateError,
)
from tournament_scheduler.season.state import canonical_state_revision

T0 = datetime(2027, 1, 9, 8, tzinfo=timezone.utc)
T1 = T0 + timedelta(hours=3)


def manual() -> SourceRef:
    return SourceRef("manual-1", SourceKind.MANUAL, T0, "Europe/Oslo", actor="operator")


def test_source_ref_enforces_accountability_and_timezone() -> None:
    with pytest.raises(ValueError):
        SourceRef("m", SourceKind.MANUAL, T0, "Europe/Oslo")
    with pytest.raises(ValueError):
        SourceRef("f", SourceKind.FILE, T0, "Europe/Oslo", document="a.xlsx")
    with pytest.raises(ValueError):
        SourceRef("l", SourceKind.LIVE, T0, "Not/AZone", fingerprint="x")
    with pytest.raises(ValueError):
        SourceRef("l", SourceKind.LIVE, datetime(2027, 1, 1), "Europe/Oslo", fingerprint="x")
    assert manual().kind is SourceKind.MANUAL  # manual-only mode needs no URL or network


def test_free_ice_and_empty_observation_are_not_booking_authority() -> None:
    window = AllocationWindow(manual(), "arena-1", T0, T1, WindowKind.AVAILABLE)
    scope = SourceScope("arena-1", T0, T1)
    empty = SourceCoverage(manual(), scope, Completeness.COMPLETE, T0, fresh_until=T1)
    for fact in (window, empty):
        assert not isinstance(fact, BookingAssertion)
        assert not hasattr(fact, "trust") and not hasattr(fact, "tournament_id")
    assert empty.is_fresh(T0) and not empty.is_fresh(T1 + timedelta(seconds=1))


def test_booking_assertion_invariants() -> None:
    with pytest.raises(ValueError):
        BookingAssertion(manual(), "", "arena-1", T0, T1, AssertionTrust.CONFIRMED)
    with pytest.raises(ValueError):
        BookingAssertion(manual(), "t-1", "arena-1", T1, T0, AssertionTrust.PROVISIONAL)
    ok = BookingAssertion(manual(), "t-1", "arena-1", T0, T1, AssertionTrust.CONFIRMED)
    assert ok.source.actor == "operator"


def test_schema_and_feature_negotiation_fail_closed() -> None:
    SchemaCompatibility("schedule", 1, 3).require(3)
    with pytest.raises(PortError) as exc:
        SchemaCompatibility("schedule", 1, 3).require(4)
    assert exc.value.code is PortErrorCode.SCHEMA_INCOMPATIBLE
    caps = PortCapabilities("x", features=frozenset({"atomic_write"}))
    caps.require("atomic_write")
    with pytest.raises(PortError) as exc:
        caps.require("revision_cas")
    assert exc.value.code is PortErrorCode.UNSUPPORTED_FEATURE
    with pytest.raises(PortError):
        PortCapabilities("old", contract_version=PORT_CONTRACT_VERSION + 1).require()


def test_publication_requires_explicit_authorization_and_exact_bundle() -> None:
    bundle = ExportBundle("rev-1", 1, (ExportArtifact("plan.xlsx", "x/y", "a" * 64, 10),))
    with pytest.raises(PortError) as exc:
        PublishIntent(DestinationKind.PAGES, "latest", bundle.fingerprint(), "rev-1", "", "")
    assert exc.value.code is PortErrorCode.AUTHORIZATION_REQUIRED
    intent = PublishIntent(DestinationKind.PAGES, "latest", bundle.fingerprint(), "rev-1", "op", "req-9")
    assert intent.matches(bundle)
    other = ExportBundle("rev-2", 1, bundle.artifacts)
    assert not intent.matches(other)

    # Any publication-relevant artifact metadata change alters the bundle identity.
    for changed in (
        ExportArtifact("plan.xlsx", "x/z", "a" * 64, 10),
        ExportArtifact("plan.xlsx", "x/y", "a" * 64, 11),
        ExportArtifact("plan.xlsx", "x/y", "b" * 64, 10),
        ExportArtifact("plan2.xlsx", "x/y", "a" * 64, 10),
    ):
        assert ExportBundle("rev-1", 1, (changed,)).fingerprint() != bundle.fingerprint()
        assert not intent.matches(ExportBundle("rev-1", 1, (changed,)))
    # Artifact order does not matter.
    two = (ExportArtifact("a", "t", "a" * 64, 1), ExportArtifact("b", "t", "b" * 64, 2))
    assert ExportBundle("r", 1, two).fingerprint() == ExportBundle("r", 1, two[::-1]).fingerprint()


def test_readiness_verdict_invariants_and_serialisation() -> None:
    ready = ReadinessReport("local", ReadinessStatus.READY, ReadinessReason.READY_CURRENT, "ok", workflow_version="v1")
    assert ready.to_dict()["reason_code"] == "ready_current"
    with pytest.raises(ValueError):
        ReadinessReport("local", ReadinessStatus.READY, ReadinessReason.READY_CURRENT, "ok")
    with pytest.raises(ValueError):
        ReadinessReport("local", ReadinessStatus.READY, ReadinessReason.DIVERGED, "x", workflow_version="v")
    with pytest.raises(ValueError):
        ReadinessReport("local", ReadinessStatus.REVIEW_REQUIRED, ReadinessReason.DIVERGED, "x", workflow_version="v")
    review = ReadinessReport("local", ReadinessStatus.REVIEW_REQUIRED, ReadinessReason.STORE_UNAVAILABLE, "no store")
    assert review.workflow_version is None
    with pytest.raises(ValueError):
        ReadinessReport("local", ReadinessStatus.READY, ReadinessReason.READY_CURRENT, "ok", workflow_version="v", canonical_revision="")
    # Readiness vouches for the workflow contract only; state is the lifecycle gate's job.
    assert ready.canonical_revision is None
    assert "does **not** vouch for canonical season state" in Path(
        "tournament_scheduler/application/ports/readiness.py"
    ).read_text(encoding="utf-8")


def _snapshot(marker: str) -> CanonicalSeasonSnapshot:
    return CanonicalSeasonSnapshot(
        season="2026-2027",
        schedule={"schema_version": 1, "plan": {"start_date": "2026-09-01", "end_date": "2027-04-30", "tournaments": []}},
        decisions={"schema_version": 1, "decisions": {"marker": marker}},
    )


def test_legacy_store_satisfies_the_store_port_unchanged(tmp_path: Path) -> None:
    store = LegacyCanonicalSeasonStore(tmp_path / "season")
    assert isinstance(store, CanonicalStorePort)
    assert not store.has_state("2026-2027")
    first = _snapshot("a")
    store.write(first, require_absent=True)
    assert store.has_state("2026-2027")
    loaded = store.load("2026-2027")
    assert loaded.schedule == first.schedule and loaded.decisions == first.decisions


def test_legacy_store_honours_port_write_semantics(tmp_path: Path, monkeypatch) -> None:
    # This test verifies the raw legacy store behavior (not the adapter).
    # The adapter translates exceptions to PortError; the raw store does not.
    store = CanonicalSeasonStore(tmp_path / "season")
    store.write(_snapshot("a"))
    base = store.load("2026-2027")
    revision = canonical_state_revision(base.schedule, base.decisions)

    # require_absent refuses to replace existing state and leaves it intact.
    with pytest.raises(SeasonStateError):
        store.write(_snapshot("b"), require_absent=True)
    assert store.load("2026-2027").decisions == base.decisions

    # A stale expected_revision is a compare-and-swap conflict; state is unchanged.
    with pytest.raises(CanonicalRevisionConflictError):
        store.write(_snapshot("b"), expected_revision="stale")
    assert store.load("2026-2027").decisions == base.decisions

    # A failed write leaves the previous complete state in place.
    def boom(*_a, **_k):
        raise OSError("injected")

    monkeypatch.setattr(store_module, "_fsync_tree", boom)
    with pytest.raises(OSError):
        store.write(_snapshot("c"), expected_revision=revision)
    monkeypatch.undo()
    assert store.load("2026-2027").decisions == base.decisions

    # Legacy exception boundary: the unchanged store does NOT yet raise PortError.
    # Translation is the phase-2 adapter's job (ADR 0009); consumers must not
    # assume the normalized error contract from the reference store today.
    assert not issubclass(CanonicalRevisionConflictError, PortError)
    assert not issubclass(SeasonStateError, PortError)

    # The matching revision commits atomically.
    store.write(_snapshot("d"), expected_revision=revision)
    assert store.load("2026-2027").decisions["decisions"]["marker"] == "d"


def test_readiness_contract_loads_without_the_package() -> None:
    """The bootstrap gate loads the file directly; it must stay self-contained."""
    path = Path("tournament_scheduler/application/ports/readiness.py")
    spec = importlib.util.spec_from_file_location("standalone_readiness", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert module.ReadinessStatus.READY.value == "READY"


@pytest.mark.parametrize("backend", ["local", "git"])
def test_store_adapters_preserve_revision_and_typed_no_write_contract(tmp_path, backend):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.store_factory import make_local_store_adapter, make_git_store_adapter
    store = (make_local_store_adapter(LocalStoreConfig(data_root=tmp_path / "store"))
             if backend == "local" else make_git_store_adapter(tmp_path / "store"))
    snapshot = _snapshot("original")
    snapshot.decisions["canonical_state_revision"] = "reviewed-revision"
    assert isinstance(store, CanonicalStorePort)
    store.write(snapshot, require_absent=True)
    assert store.revision(snapshot.season) == "reviewed-revision"
    with pytest.raises(PortError) as exc:
        store.write(_snapshot("rejected"), expected_revision="stale")
    assert exc.value.code is PortErrorCode.REVISION_CONFLICT
    assert isinstance(exc.value, CanonicalRevisionConflictError)
    assert exc.value.current_revision == "reviewed-revision"
    assert store.load(snapshot.season).decisions == snapshot.decisions
    store.write(_snapshot("accepted"), expected_revision="reviewed-revision")
    assert store.load(snapshot.season).decisions["decisions"]["marker"] == "accepted"


def test_local_store_uses_stable_writer_lock_and_validated_data_root(tmp_path):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    config = LocalStoreConfig(data_root=tmp_path / "new" / "store", layout="monolithic", lock_timeout=0)
    first, second = LocalCanonicalSeasonStore(config), LocalCanonicalSeasonStore(config)
    first.write(_snapshot("first"))
    assert first.acquire_lock("2026-2027", timeout=0)
    try:
        assert not second.acquire_lock("2026-2027", timeout=0)
    finally:
        first.release_lock("2026-2027")
    second.write(_snapshot("second"))
    assert first.acquire_lock("2026-2027", timeout=0)
    first.release_lock("2026-2027")
    assert first.load("2026-2027").decisions["decisions"]["marker"] == "second"
    with pytest.raises(PortError):
        first.load("../escape")
    assert not (tmp_path / "new" / "escape").exists()


def test_local_store_refuses_corrupt_manifest_without_replacing_it(tmp_path):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    root = tmp_path / "store"
    root.mkdir()
    manifest = root / "store_manifest.json"
    manifest.write_bytes(b"broken metadata")
    with pytest.raises(PortError) as exc:
        LocalCanonicalSeasonStore(LocalStoreConfig(data_root=root))
    assert exc.value.code is PortErrorCode.SCHEMA_INCOMPATIBLE
    assert manifest.read_bytes() == b"broken metadata"


def test_service_preserves_injected_store_object_and_native_default(tmp_path):
    from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
    class FalseyStore(CanonicalSeasonStore):
        def __bool__(self):
            return False
    store = FalseyStore(tmp_path)
    assert CanonicalSeasonService(store=store).store is store
    assert type(CanonicalSeasonService(root=tmp_path).store) is CanonicalSeasonStore


@pytest.mark.parametrize("backend", ["git", "legacy"])
def test_adapters_do_not_erase_committed_durability_failure(tmp_path, monkeypatch, backend):
    from tournament_scheduler.infrastructure.canonical_season_store import CanonicalCommitDurabilityError
    from tournament_scheduler.infrastructure.store_factory import make_git_store_adapter, make_legacy_store_adapter
    store = (make_git_store_adapter if backend == "git" else make_legacy_store_adapter)(tmp_path)
    failure = CanonicalCommitDurabilityError("injected post-install fsync failure")
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(store._store, "write", fail)
    with pytest.raises(CanonicalCommitDurabilityError) as exc:
        store.write(_snapshot("installed"))
    assert exc.value is failure and exc.value.committed is True


def test_local_store_rejects_unsafe_evidence_before_installing(tmp_path):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=tmp_path, layout="monolithic"))
    snapshot = _snapshot("original")
    store.write(snapshot)
    with pytest.raises(PortError):
        store.write(_snapshot("rejected"), extra_evidence={"../../escape": b"invalid"})
    assert store.load(snapshot.season).decisions == snapshot.decisions
    assert not (tmp_path.parent / "escape").exists()


@pytest.mark.parametrize("backend", ["local", "git"])
def test_adapter_backup_restores_complete_aggregate_and_rejects_corruption(tmp_path, backend):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.store_factory import make_local_store_adapter, make_git_store_adapter
    from tournament_scheduler.infrastructure.local_store_support import LocalStoreBackupError
    root = tmp_path / backend
    store = (make_local_store_adapter(LocalStoreConfig(data_root=root, layout="monolithic", lock_timeout=0))
             if backend == "local" else make_git_store_adapter(root))
    snapshot = _snapshot("reviewed")
    snapshot.decisions["canonical_state_revision"] = "reviewed"
    snapshot = CanonicalSeasonSnapshot(snapshot.season, snapshot.schedule, snapshot.decisions, {"context": "reviewed"})
    store.write(snapshot, extra_evidence={"evidence/record.txt": b"archived evidence"})
    backup_id = store.create_backup(snapshot.season, label="operator backup")
    store.write(_snapshot("changed"))
    store.restore_backup(snapshot.season, backup_id)
    restored = store.load(snapshot.season)
    assert restored.schedule == snapshot.schedule and restored.decisions == snapshot.decisions
    assert restored.export_context == snapshot.export_context
    assert (root / snapshot.season / "evidence/record.txt").read_bytes() == b"archived evidence"
    backup = root / ".store-backups" / snapshot.season / backup_id
    (backup / "evidence/record.txt").write_bytes(b"corrupt backup")
    with pytest.raises(LocalStoreBackupError):
        store.restore_backup(snapshot.season, backup_id)
    assert store.load(snapshot.season).decisions == restored.decisions


def test_local_complete_history_does_not_replace_native_schedule_archive(tmp_path):
    from tournament_scheduler.application.ports.store_config import LocalStoreConfig
    from tournament_scheduler.infrastructure.store_factory import make_local_store_adapter
    store = make_local_store_adapter(LocalStoreConfig(data_root=tmp_path))
    snapshot = _snapshot("reviewed")
    snapshot.decisions["canonical_state_revision"] = "reviewed-revision"
    revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    native_archive = tmp_path / "revisions" / snapshot.season / f"{revision}.json"
    native_archive.parent.mkdir(parents=True)
    native_archive.write_bytes(b"native schedule-only archive")
    store.write(snapshot)
    later = _snapshot("later")
    later.decisions["canonical_state_revision"] = "later-revision"
    store.write(later)
    assert store.load_at_revision(snapshot.season, "") is None
    assert native_archive.read_bytes() == b"native schedule-only archive"
    historical = store.load_at_revision(snapshot.season, revision)
    assert historical is not None and historical.decisions == snapshot.decisions


def test_git_schedule_only_archive_is_not_a_complete_historical_aggregate(tmp_path):
    import json
    from tournament_scheduler.infrastructure.store_factory import make_git_store_adapter
    store = make_git_store_adapter(tmp_path)
    current = _snapshot("current decisions")
    current.decisions["canonical_state_revision"] = "current"
    store.write(current)
    archive = tmp_path / "revisions" / current.season / "historical.json"
    archive.parent.mkdir(parents=True)
    archive.write_text(json.dumps({**current.schedule, "revision": "historical"}))
    assert store.load_at_revision(current.season, "historical") is None
    assert store.load_at_revision(current.season, "") is None
    assert store.load(current.season).decisions == current.decisions
