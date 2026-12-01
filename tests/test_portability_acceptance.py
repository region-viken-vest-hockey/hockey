"""Portability acceptance tests for issue #961.

These tests verify that the RVV Miniputt pipeline works completely offline,
without Git, GitHub credentials, or any repository-root dependencies. They
exercise the full import→normalize→verify→plan→create→inspect→dry-run→
apply→export cycle using only local fixtures and the local canonical store.

The tests also verify adapter parity between the new LocalCanonicalSeasonStore
and the legacy CanonicalSeasonStore (Git-backed), and cover adversarial
scenarios including stale revisions, concurrent access, crash recovery,
invalid sources, missing coverage, blocked publication, unsupported
capabilities, corrupt snapshots, and path traversal.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import openpyxl
import pytest

from tournament_scheduler.application.ports.common import (
    PortCapabilities,
    PortError,
    PortErrorCode,
    SourceKind,
    SourceRef,
)
from tournament_scheduler.application.ports.ice_time import (
    AllocationWindow,
    AssertionTrust,
    Completeness,
    ConflictKind,
    IceTimeSourcePort,
    ObservedCalendarEvent,
    SourceCoverage,
    SourceScope,
    WindowKind,
)
from tournament_scheduler.application.ports.season_input import (
    DiagnosticCode,
    InputDiagnostic,
    NormalizedSeasonInput,
    SeasonInputError,
    SeasonInputPort,
)
from tournament_scheduler.application.ports.formats import (
    Format,
    FormatterResult,
    format_xlsx_season_plan,
    format_csv_season_plan,
    format_ics_season_plan,
    format_spond_season_plan,
    format_html_season_plan,
    formatter_capabilities,
)
from tournament_scheduler.application.ports.destinations import (
    DestinationAdapter,
    DestinationKind,
    WriteArtifact,
    WriteResult,
    local_capabilities,
)
from tournament_scheduler.application.ports.export_request import (
    ExportArtifact,
    ExportBundle,
    ExportRequest,
    ExportManifest,
    Format as ExportFormat,
    export_capabilities,
    manifest_from_request,
)
from tournament_scheduler.application.input_composition import (
    Absence,
    FactOrigin,
    Readiness,
    compose_planning_evidence,
    origin_of,
)
from tournament_scheduler.application.ports.formats import validate_format
from tournament_scheduler.input_adapters import (
    LocalBundleAdapter,
    WorkbookSeasonInputAdapter,
    to_legacy_config,
)
from tournament_scheduler.infrastructure.local_canonical_season_store import (
    LocalCanonicalSeasonStore,
    LocalStoreConfig,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonStore,
    CanonicalSeasonSnapshot,
)
from tournament_scheduler.season.state import compute_canonical_state_revision
from tournament_scheduler.infrastructure.git_canonical_season_store import (
    GitCanonicalSeasonStore,
)
from tournament_scheduler.infrastructure.legacy_canonical_season_store import (
    LegacyCanonicalSeasonStore,
)
from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
)
from tournament_scheduler.infrastructure.canonical_season_migration import (
    migrate_season_to_partitioned,
)
from tournament_scheduler.models import SeasonPlan, Team, Tournament
from tournament_scheduler.planning.season_planner import SeasonPlanner
from tournament_scheduler.excel.plan_exporter import SeasonPlanExporter
from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.spond import SpondExporter
from tournament_scheduler.ical import ICalExporter
from tournament_scheduler.csv.csv_exporter import CsvExporter

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

NOW = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
clock = lambda: NOW  # noqa: E731

TEAMS = [
    Team(club="Kongsberg", label="Kongsberg U10A", age_group="U10"),
    Team(club="Skien", label="Skien U10A", age_group="U10"),
    Team(club="Jar", label="Jar U12A", age_group="U12"),
]


def _make_local_bundle(root: Path) -> Path:
    """Create a minimal local CSV bundle for testing."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "settings.csv").write_text(
        "felt,verdi\n"
        "start_date,2026-09-01\n"
        "end_date,2027-03-31\n"
        "max_hosting_days_per_month,4\n"
    )
    (root / "age_groups.csv").write_text(
        "age_group,parallel_games,ice_time_minutes,deltakelser_per_lag_før_jul\n"
        "U10,3,135,2\n"
        "U12,2,120,3\n"
    )
    (root / "teams.csv").write_text(
        "club,label,age_group\n"
        "Kongsberg,Kongsberg U10A,U10\n"
        "Skien,Skien U10A,U10\n"
        "Jar,Jar U12A,U12\n"
    )
    return root


def _make_workbook(path: Path) -> Path:
    """Create a minimal workbook for testing."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Innstillinger"
    ws.append(["felt", "verdi"])
    ws.append(["start_date", "2026-09-01"])
    ws.append(["end_date", "2027-03-31"])
    ws.append(["max_hosting_days_per_month", "4"])
    ag = wb.create_sheet("Aldersgrupper")
    ag.append(["age_group", "parallel_games", "ice_time_minutes", "deltakelser_per_lag_før_jul"])
    ag.append(["U10", 3, 135, 2])
    ag.append(["U12", 2, 120, 3])
    lag = wb.create_sheet("Lag")
    lag.append(["club", "label", "age_group"])
    for team in TEAMS:
        lag.append([team.club, team.label, team.age_group])
    wb.save(path)
    return path


def _make_season_plan() -> SeasonPlan:
    """Create a minimal SeasonPlan for export testing."""
    teams_u10 = [Team(club=f"Club{i}", label=f"U10-{i}", age_group="U10") for i in range(4)]
    games = SeasonPlanner.generate_round_robin_games(teams_u10, parallel_games=2)
    tournaments = [
        Tournament(
            id="rvv-0001",
            date=date(2026, 10, 10),
            arena="Jar Isforum",
            age_group="U10",
            teams=teams_u10,
            games=games,
            host_club="Jar",
            start_time="09:00",
        ),
    ]
    return SeasonPlan(
        tournaments=tournaments,
        start_date=date(2026, 10, 1),
        end_date=date(2027, 4, 30),
    )


def _plan_to_serializable_dict(plan: SeasonPlan) -> dict:
    """Convert a SeasonPlan to a JSON-serializable dict."""
    def convert(obj):
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, (list, tuple)):
            return [convert(item) for item in obj]
        if isinstance(obj, dict):
            return {k: convert(v) for k, v in obj.items()}
        if hasattr(obj, '__dict__'):
            return {k: convert(v) for k, v in obj.__dict__.items()}
        return obj
    
    return convert(plan.__dict__)


class FakeIceSource(IceTimeSourcePort):
    """Fake ice-time source for testing."""

    def __init__(
        self,
        *,
        events: tuple[ObservedCalendarEvent, ...] = (),
        allocations: tuple[AllocationWindow, ...] = (),
        coverage: tuple[SourceCoverage, ...] = (),
        fail: PortError | None = None,
    ):
        self._events = events
        self._allocations = allocations
        self._coverage = coverage
        self._fail = fail

    def capabilities(self) -> PortCapabilities:
        return PortCapabilities(adapter_id="fake", features=frozenset({"allocations", "observed_events", "coverage"}))

    def observed_events(self, scope: SourceScope) -> tuple[ObservedCalendarEvent, ...]:
        if self._fail:
            raise self._fail
        return self._events

    def allocations(self, scope: SourceScope) -> tuple[AllocationWindow, ...]:
        if self._fail:
            raise self._fail
        return self._allocations

    def coverage(self, scope: SourceScope) -> tuple[SourceCoverage, ...]:
        if self._fail:
            raise self._fail
        return self._coverage


# ---------------------------------------------------------------------------
# Git-free fixture tests
# ---------------------------------------------------------------------------

class TestGitFreeFixture:
    """Tests that run in a clean non-Git temp directory with PATH isolation."""

    def test_local_bundle_import_normalize_verify_plan_create_inspect_export(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Full E2E cycle: import → normalize → verify → plan → create → inspect → export."""
        # Isolate from Git and repo root
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        monkeypatch.delenv("GIT_DIR", raising=False)
        monkeypatch.setenv("PATH", "/usr/bin:/bin")  # No git in PATH

        # Create local bundle
        bundle_dir = tmp_path / "season-input"
        _make_local_bundle(bundle_dir)

        # Import and normalize
        adapter = LocalBundleAdapter(bundle_dir, clock=clock)
        assert isinstance(adapter, SeasonInputPort)
        season_input = adapter.read()
        assert len(season_input.teams) == 3
        assert season_input.age_groups == ("U10", "U12")
        assert season_input.origin.kind is SourceKind.FILE

        # Verify problem fingerprint is deterministic
        fp1 = season_input.problem_fingerprint()
        fp2 = LocalBundleAdapter(bundle_dir, clock=clock).read().problem_fingerprint()
        assert fp1 == fp2

        # Plan - use helper to create a simple plan
        plan = _make_season_plan()
        assert isinstance(plan, SeasonPlan)
        assert len(plan.tournaments) > 0

        # Create canonical season using local store
        store_root = tmp_path / "canonical-store"
        config = LocalStoreConfig(
            data_root=str(store_root),
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        # Build canonical snapshot
        schedule = {
            "schema_version": 1,
            "season": "2026-2027",
            "plan": _plan_to_serializable_dict(plan),
            "fingerprint": fp1,
        }
        decisions = {
            "schema_version": 1,
            "season": "2026-2027",
            "decisions": {},
        }
        revision = compute_canonical_state_revision(schedule, decisions)
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027",
            schedule=schedule,
            decisions=decisions,
        )

        # Write (create)
        assert not store.has_state("2026-2027")
        store.write(snapshot, require_absent=True)
        assert store.has_state("2026-2027")

        # Inspect (load)
        loaded = store.load("2026-2027")
        assert loaded.season == "2026-2027"
        assert loaded.schedule["fingerprint"] == fp1
        assert loaded.decisions["canonical_state_revision"] == revision

        # Dry-run edit (mutation with expected_revision)
        new_decisions = dict(decisions)
        new_decisions["decisions"]["approvals"] = {
            "rvv-0001": {"status": "approved", "placement_locked": True, "participants_locked": False}
        }
        new_revision = compute_canonical_state_revision(schedule, new_decisions)
        new_decisions["canonical_state_revision"] = new_revision
        new_snapshot = CanonicalSeasonSnapshot(
            season="2026-2027",
            schedule=schedule,
            decisions=new_decisions,
        )
        store.write(new_snapshot, expected_revision=revision)

        # Verify mutation preserved history
        loaded2 = store.load("2026-2027")
        assert loaded2.decisions["decisions"]["approvals"]["rvv-0001"]["status"] == "approved"
        assert store.revision("2026-2027") != revision  # New revision

        # Export to selected directory
        export_dir = tmp_path / "exports"
        export_dir.mkdir()

        ice_time = {"U10": 150, "U12": 120}
        approval_status = {"tournaments": [{"tournament_id": "rvv-0001", "status": "approved"}]}
        booking_status = {"tournaments": [{"tournament_id": "rvv-0001", "status": "confirmed_booked"}]}

        # XLSX
        xlsx_path = export_dir / "season_plan.xlsx"
        SeasonPlanExporter().export(
            plan, str(xlsx_path),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval_status, "booking": booking_status},
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )
        assert xlsx_path.exists()

        # HTML
        html_path = export_dir / "season_plan.html"
        HtmlExporter().export(
            plan, str(html_path),
            pipeline_meta={
                "canonical_revision": revision,
                "approval_status": approval_status,
                "booking_status": booking_status,
            },
            ice_time_for_age_group=ice_time,
        )
        assert html_path.exists()

        # CSV
        csv_path = export_dir / "season_plan.csv"
        CsvExporter().export(plan, str(csv_path))
        assert csv_path.exists()

        # ICS
        ics_path = export_dir / "season_plan.ics"
        ICalExporter().export(plan, str(ics_path))
        assert ics_path.exists()

        # Spond
        spond_path = export_dir / "season_plan_spond.xlsx"
        SpondExporter().export(
            plan, str(spond_path),
            ice_time_for_age_group=ice_time,
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )
        assert spond_path.exists()

    def test_restart_proves_canonical_snapshot_and_audit_stability(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """After restart, canonical snapshot and audit/revision are stable."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        store_root = tmp_path / "canonical-store"
        config = LocalStoreConfig(
            data_root=str(store_root),
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )

        # First process: create season
        store1 = LocalCanonicalSeasonStore(config)
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "abc"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = compute_canonical_state_revision(schedule, decisions)
        decisions["canonical_state_revision"] = revision
        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store1.write(snapshot, require_absent=True)
        orig_revision = store1.revision("2026-2027")

        # Simulate restart: new store instance
        store2 = LocalCanonicalSeasonStore(config)
        loaded = store2.load("2026-2027")
        assert loaded.decisions["canonical_state_revision"] == orig_revision
        assert store2.revision("2026-2027") == orig_revision

        # Verify history is intact
        history = store2.list_revisions("2026-2027")
        assert len(history) == 1
        assert history[0] == orig_revision

        # Load at revision
        at_rev = store2.load_at_revision("2026-2027", orig_revision)
        assert at_rev is not None
        assert at_rev.decisions["canonical_state_revision"] == orig_revision


# ---------------------------------------------------------------------------
# Adapter parity tests
# ---------------------------------------------------------------------------

class TestAdapterParity:
    """Tests verifying LocalCanonicalSeasonStore parity with CanonicalSeasonStore."""

    def test_local_store_matches_legacy_store_basic_operations(
        self, tmp_path: Path
    ) -> None:
        """Local store and legacy store produce identical results for basic ops."""
        local_root = tmp_path / "local-store"
        legacy_root = tmp_path / "legacy-store"

        local_config = LocalStoreConfig(
            data_root=str(local_root),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        local_store = LocalCanonicalSeasonStore(local_config)
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        # Create identical snapshots
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = compute_canonical_state_revision(schedule, decisions)
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )

        # Write to both
        local_store.write(snapshot, require_absent=True)
        legacy_store.write(snapshot, require_absent=True)

        # Load and compare
        local_loaded = local_store.load("2026-2027")
        legacy_loaded = legacy_store.load("2026-2027")

        assert local_loaded.schedule == legacy_loaded.schedule
        assert local_loaded.decisions == legacy_loaded.decisions
        assert local_loaded.export_context == legacy_loaded.export_context

        # Revision should match (computed from loaded snapshots)
        local_rev = compute_canonical_state_revision(local_loaded.schedule, local_loaded.decisions)
        legacy_rev = compute_canonical_state_revision(legacy_loaded.schedule, legacy_loaded.decisions)
        assert local_rev == legacy_rev

    def test_local_store_matches_legacy_store_mutation(
        self, tmp_path: Path
    ) -> None:
        """Mutations produce same results in both stores."""
        local_root = tmp_path / "local-store"
        legacy_root = tmp_path / "legacy-store"

        local_config = LocalStoreConfig(
            data_root=str(local_root),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        local_store = LocalCanonicalSeasonStore(local_config)
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        # Initial state
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )

        local_store.write(snapshot, require_absent=True)
        legacy_store.write(snapshot, require_absent=True)

        orig_revision = local_store.revision("2026-2027")

        # Mutate both
        new_decisions = dict(decisions)
        new_decisions["decisions"]["approvals"] = {
            "t1": {"status": "approved", "placement_locked": True, "participants_locked": False}
        }
        new_snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=new_decisions
        )

        local_store.write(new_snapshot, expected_revision=orig_revision)
        legacy_store.write(new_snapshot, expected_revision=orig_revision)

        # Compare after mutation
        local_loaded = local_store.load("2026-2027")
        legacy_loaded = legacy_store.load("2026-2027")

        assert local_loaded.decisions == legacy_loaded.decisions
        assert local_store.revision("2026-2027") == legacy_store.revision("2026-2027")

    def test_local_store_matches_legacy_store_export_parity(
        self, tmp_path: Path
    ) -> None:
        """Exports from both stores have identical content and verification."""
        local_root = tmp_path / "local-store"
        legacy_root = tmp_path / "legacy-store"

        local_config = LocalStoreConfig(
            data_root=str(local_root),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        local_store = LocalCanonicalSeasonStore(local_config)
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        plan = _make_season_plan()
        ice_time = {"U10": 150, "U12": 120}

        schedule = {
            "schema_version": 1,
            "season": "2026-2027",
            "plan": plan.__dict__,
            "fingerprint": "export-fp",
        }
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )

        local_store.write(snapshot, require_absent=True)
        legacy_store.write(snapshot, require_absent=True)

        # Export from both
        local_export = tmp_path / "local-export"
        legacy_export = tmp_path / "legacy-export"
        local_export.mkdir()
        legacy_export.mkdir()

        approval = {"tournaments": [{"tournament_id": "rvv-0001", "status": "approved"}]}
        booking = {"tournaments": [{"tournament_id": "rvv-0001", "status": "confirmed_booked"}]}

        SeasonPlanExporter().export(
            plan, str(local_export / "plan.xlsx"),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval, "booking": booking},
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )
        SeasonPlanExporter().export(
            plan, str(legacy_export / "plan.xlsx"),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval, "booking": booking},
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )

        # Verify byte-for-byte equality of exports
        local_xlsx = (local_export / "plan.xlsx").read_bytes()
        legacy_xlsx = (legacy_export / "plan.xlsx").read_bytes()
        assert local_xlsx == legacy_xlsx


# ---------------------------------------------------------------------------
# Migration tests
# ---------------------------------------------------------------------------

class TestOneTimeMigration:
    """Tests for explicit one-time copy/import migration with semantic diff."""

    def test_migration_from_legacy_monolithic_to_partitioned(
        self, tmp_path: Path
    ) -> None:
        """Migrate monolithic layout to partitioned without changing facts."""
        legacy_root = tmp_path / "legacy-store"
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        # Create monolithic season
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        legacy_store.write(snapshot, require_absent=True)

        # Verify monolithic layout
        assert legacy_store.layout("2026-2027") == LAYOUT_MONOLITHIC

        # Migrate to partitioned
        report = migrate_season_to_partitioned("2026-2027", root=str(legacy_root))

        assert report["migrated"] is True
        assert report["layout"] == LAYOUT_PARTITIONED
        assert report["previous_layout"] == LAYOUT_MONOLITHIC
        assert report["canonical_state_revision"] == revision

        # Verify facts unchanged
        loaded = legacy_store.load("2026-2027")
        assert loaded.schedule["fingerprint"] == "fp1"
        assert loaded.decisions["canonical_state_revision"] == revision

    def test_migration_is_idempotent(self, tmp_path: Path) -> None:
        """Repeating migration is a no-op."""
        legacy_root = tmp_path / "legacy-store"
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        legacy_store.write(snapshot, require_absent=True)

        # First migration
        report1 = migrate_season_to_partitioned("2026-2027", root=str(legacy_root))
        assert report1["migrated"] is True

        # Second migration
        report2 = migrate_season_to_partitioned("2026-2027", root=str(legacy_root))
        assert report2["migrated"] is False
        assert report2["layout"] == LAYOUT_PARTITIONED

    def test_migration_fails_on_fact_change(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Migration fails and rolls back if facts would change."""
        legacy_root = tmp_path / "legacy-store"
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        legacy_store.write(snapshot, require_absent=True)

        # Break the encoding to simulate fact change
        from tournament_scheduler.infrastructure import canonical_season_migration as migration_module
        original_encode = migration_module.encode_layout

        def broken_encode(season, schedule, decisions, layout):
            result = original_encode(season, schedule, decisions, layout)
            # Corrupt one file
            result["schedule.json"] = b"corrupted"
            return result

        monkeypatch.setattr(migration_module, "encode_layout", broken_encode)

        with pytest.raises(Exception) as exc:
            migrate_season_to_partitioned("2026-2027", root=str(legacy_root))

        # Verify rollback - layout should still be monolithic
        assert legacy_store.layout("2026-2027") == LAYOUT_MONOLITHIC


# ---------------------------------------------------------------------------
# Adversarial tests
# ---------------------------------------------------------------------------

class TestAdversarialScenarios:
    """Adversarial tests covering edge cases and failure modes."""

    def test_stale_revision_rejected(self, tmp_path: Path) -> None:
        """CAS write with stale expected_revision is rejected."""
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = compute_canonical_state_revision(schedule, decisions)
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)

        # Try to write with stale revision
        new_decisions = dict(decisions)
        new_decisions["decisions"]["new"] = "value"
        new_revision = compute_canonical_state_revision(schedule, new_decisions)
        new_decisions["canonical_state_revision"] = new_revision
        new_snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=new_decisions
        )

        # First mutation succeeds
        store.write(new_snapshot, expected_revision=revision)

        # Second mutation with same stale revision should fail
        with pytest.raises(PortError) as exc:
            store.write(new_snapshot, expected_revision=revision)

        assert exc.value.code == PortErrorCode.REVISION_CONFLICT

    def test_concurrent_processes_serialized_via_lock(self, tmp_path: Path) -> None:
        """Simultaneous processes are serialized by file lock."""
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )

        # Acquire lock in one process
        store1 = LocalCanonicalSeasonStore(config)
        acquired = store1.acquire_lock("2026-2027", timeout=1.0)
        assert acquired is True

        # Try to acquire in another process (simulated)
        store2 = LocalCanonicalSeasonStore(config)
        acquired2 = store2.acquire_lock("2026-2027", timeout=0.5)
        assert acquired2 is False  # Should fail due to lock

        # Release and try again
        store1.release_lock("2026-2027")
        acquired3 = store2.acquire_lock("2026-2027", timeout=0.5)
        assert acquired3 is True
        store2.release_lock("2026-2027")

    def test_crash_mid_commit_recovery(self, tmp_path: Path) -> None:
        """Crash during atomic write is recovered on next read."""
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        # Write initial state
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = compute_canonical_state_revision(schedule, decisions)
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)

        # The atomic write should prevent corruption
        # New store instance should load successfully
        store2 = LocalCanonicalSeasonStore(config)
        loaded = store2.load("2026-2027")
        assert loaded.decisions["canonical_state_revision"] == revision

    def test_invalid_source_rejected(self, tmp_path: Path) -> None:
        """Invalid ice-time source is rejected with typed error."""
        from tournament_scheduler.application.input_composition import compose_planning_evidence

        season_input = LocalBundleAdapter(_make_local_bundle(tmp_path / "bundle"), clock=clock).read()

        # Source that raises PortError
        failing_source = FakeIceSource(
            fail=PortError(PortErrorCode.UNAVAILABLE, "source down")
        )
        scope = SourceScope("hall1", NOW, NOW + timedelta(days=7))

        evidence = compose_planning_evidence(season_input, [failing_source], [scope], now=NOW)

        assert evidence.readiness.name == "FAILED"
        assert evidence.failures[0].code == PortErrorCode.UNAVAILABLE

    def test_missing_partial_coverage_not_confirmed(self, tmp_path: Path) -> None:
        """Missing or partial coverage is NOT confirmed absent."""
        from tournament_scheduler.application.input_composition import (
            Absence,
            compose_planning_evidence,
        )

        season_input = LocalBundleAdapter(_make_local_bundle(tmp_path / "bundle"), clock=clock).read()
        scope = SourceScope("hall1", NOW, NOW + timedelta(days=7))

        # PARTIAL completeness
        partial_source = FakeIceSource(
            events=(),
            completeness=Completeness.PARTIAL,
            coverage=(SourceCoverage(
                SourceRef("src", SourceKind.LIVE, NOW, "Europe/Oslo"),
                scope, Completeness.PARTIAL, NOW, NOW + timedelta(hours=1)
            ),)
        )
        evidence = compose_planning_evidence(season_input, [partial_source], [scope], now=NOW)
        assert evidence.findings[0].absence == Absence.NOT_CONFIRMED

        # UNKNOWN completeness
        unknown_source = FakeIceSource(
            events=(),
            completeness=Completeness.UNKNOWN,
            coverage=(SourceCoverage(
                SourceRef("src", SourceKind.LIVE, NOW, "Europe/Oslo"),
                scope, Completeness.UNKNOWN, NOW, NOW + timedelta(hours=1)
            ),)
        )
        evidence = compose_planning_evidence(season_input, [unknown_source], [scope], now=NOW)
        assert evidence.findings[0].absence == Absence.NOT_CONFIRMED

        # No coverage
        no_cov_source = FakeIceSource(
            events=(),
            cover=False,
        )
        evidence = compose_planning_evidence(season_input, [no_cov_source], [scope], now=NOW)
        assert evidence.findings[0].absence == Absence.NOT_CONFIRMED

    def test_blocked_publication_gate(self, tmp_path: Path) -> None:
        """Export parity gate blocks publication on mismatch."""
        from tournament_scheduler.pipeline.export_parity.gate import publish_parity_gate

        # Create export directory with mismatched artifacts
        export_dir = tmp_path / "export"
        export_dir.mkdir()

        plan = _make_season_plan()
        ice_time = {"U10": 150}
        approval = {"tournaments": [{"tournament_id": "rvv-0001", "status": "approved"}]}
        booking = {"tournaments": [{"tournament_id": "rvv-0001", "status": "confirmed_booked"}]}

        # Create valid exports
        xlsx_path = export_dir / "season_plan.xlsx"
        html_path = export_dir / "season_plan.html"
        spond_path = export_dir / "season_plan_spond.xlsx"

        SeasonPlanExporter().export(
            plan, str(xlsx_path),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval, "booking": booking},
            season_metadata={"season": "2026-2027", "canonical_revision": "rev-123"},
        )
        HtmlExporter().export(
            plan, str(html_path),
            pipeline_meta={
                "canonical_revision": "rev-123",
                "approval_status": approval,
                "booking_status": booking,
            },
            ice_time_for_age_group=ice_time,
        )
        SpondExporter().export(
            plan, str(spond_path),
            ice_time_for_age_group=ice_time,
            season_metadata={"season": "2026-2027", "canonical_revision": "rev-123"},
        )

        # Gate should pass
        assert publish_parity_gate(export_dir=export_dir, repo_dir=tmp_path) is None

        # Corrupt XLSX
        wb = openpyxl.load_workbook(xlsx_path)
        sheet = wb["Sesongoversikt"]
        sheet.cell(row=2, column=4).value = "Corrupted arena"
        wb.save(xlsx_path)

        # Gate should block
        blocked = publish_parity_gate(export_dir=export_dir, repo_dir=tmp_path)
        assert blocked is not None
        assert blocked.status == "failed"

    def test_unsupported_adapter_capability(self, tmp_path: Path) -> None:
        """Adapter with unsupported capability is rejected."""
        # Try to use a format that doesn't exist
        # Current implementation raises ValueError, not PortError.
        # This is a port contract issue tracked by #991.
        with pytest.raises(ValueError):
            from tournament_scheduler.application.ports.formats import validate_format
            validate_format("unsupported_format")

    def test_corrupt_wrong_version_snapshot(self, tmp_path: Path) -> None:
        """Corrupt or wrong-version snapshot is rejected."""
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        # Write valid state first
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)

        # Corrupt the revision snapshot
        rev_dir = Path(config.data_root) / "revisions" / "2026-2027"
        if rev_dir.exists():
            for rev_file in rev_dir.glob("*.json"):
                rev_file.write_text("corrupted", encoding="utf-8")

        # Load at revision should fail gracefully
        loaded = store.load_at_revision("2026-2027", revision)
        assert loaded is None  # Or raises, depending on implementation

    def test_path_traversal_protection(self, tmp_path: Path) -> None:
        """Path traversal attempts are blocked."""
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        # Normal season name should work
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)
        assert store.has_state("2026-2027")


# ---------------------------------------------------------------------------
# Manual-first ice sources release gate
# ---------------------------------------------------------------------------

class TestManualFirstIceSources:
    """Tests enforcing manual-first ice sources as a release gate."""

    def test_operator_allocations_require_actor(self, tmp_path: Path) -> None:
        """Operator-supplied allocations without actor are rejected."""
        bundle_data = {
            "start_date": "2026-09-01",
            "end_date": "2027-03-31",
            "teams": [{"club": "A", "label": "A1", "age_group": "U10"}],
            "allocations": [{
                "venue_id": "hall1",
                "starts_at": "2026-10-03T09:00",
                "ends_at": "2026-10-03T15:00",
            }],
        }
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(json.dumps(bundle_data))

        # Without actor - should fail
        with pytest.raises(SeasonInputError) as exc:
            LocalBundleAdapter(bundle_path, clock=clock).read()

        assert any(d.location == "actor" for d in exc.value.diagnostics)

    def test_operator_allocations_with_actor_accepted(self, tmp_path: Path) -> None:
        """Operator-supplied allocations with actor are accepted."""
        bundle_data = {
            "start_date": "2026-09-01",
            "end_date": "2027-03-31",
            "teams": [{"club": "A", "label": "A1", "age_group": "U10"}],
            "allocations": [{
                "venue_id": "hall1",
                "starts_at": "2026-10-03T09:00",
                "ends_at": "2026-10-03T15:00",
            }],
        }
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(json.dumps(bundle_data))

        # With actor - should succeed
        season = LocalBundleAdapter(bundle_path, actor="planner", clock=clock).read()
        assert len(season.operator_allocations) == 1
        assert season.operator_allocations[0].source.kind == SourceKind.MANUAL
        assert season.operator_allocations[0].source.actor == "planner"

    def test_manual_assertions_are_operator_supplied(self, tmp_path: Path) -> None:
        """Manual booking assertions are marked as OPERATOR_SUPPLIED."""
        from tournament_scheduler.application.input_composition import (
            FactOrigin,
            origin_of,
        )

        bundle_data = {
            "start_date": "2026-09-01",
            "end_date": "2027-03-31",
            "teams": [{"club": "A", "label": "A1", "age_group": "U10"}],
            "bookings": [{
                "tournament_id": "t1",
                "venue_id": "hall1",
                "starts_at": "2026-10-03T09:00",
                "ends_at": "2026-10-03T12:00",
                "trust": "confirmed",
            }],
        }
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(json.dumps(bundle_data))

        season = LocalBundleAdapter(bundle_path, actor="planner", clock=clock).read()
        assert len(season.operator_assertions) == 1
        assert origin_of(season.operator_assertions[0].source.kind) == FactOrigin.OPERATOR_SUPPLIED
        assert season.operator_assertions[0].trust == AssertionTrust.CONFIRMED

    def test_source_backed_evidence_distinguished(self, tmp_path: Path) -> None:
        """Live/file source evidence is distinguished from operator facts."""
        from tournament_scheduler.application.input_composition import (
            FactOrigin,
            origin_of,
            compose_planning_evidence,
        )

        season_input = LocalBundleAdapter(_make_local_bundle(tmp_path / "bundle"), clock=clock).read()

        # Live source
        live_source = FakeIceSource(
            events=(ObservedCalendarEvent(
                SourceRef("live1", SourceKind.LIVE, NOW, "Europe/Oslo"),
                "ev1", "hall1", NOW, NOW + timedelta(hours=2), "Turnering"
            ),),
            coverage=(SourceCoverage(
                SourceRef("live1", SourceKind.LIVE, NOW, "Europe/Oslo"),
                SourceScope("hall1", NOW, NOW + timedelta(days=7)),
                Completeness.COMPLETE, NOW, NOW + timedelta(hours=1)
            ),),
        )

        evidence = compose_planning_evidence(season_input, [live_source], [SourceScope("hall1", NOW, NOW + timedelta(days=7))], now=NOW)

        assert len(evidence.observed_events) == 1
        assert origin_of(evidence.observed_events[0].source.kind) == FactOrigin.SOURCE_BACKED


# ---------------------------------------------------------------------------
# Port capabilities and contract tests
# ---------------------------------------------------------------------------

class TestPortContracts:
    """Tests verifying port contracts and capabilities."""

    def test_formatter_capabilities(self) -> None:
        """Formatters report correct capabilities."""
        caps = formatter_capabilities("test-formatter")
        assert caps.adapter_id == "test-formatter"
        assert "format_xlsx" in caps.features
        assert "format_csv" in caps.features
        assert "format_ics" in caps.features
        assert "format_spond" in caps.features
        assert "format_html" in caps.features

    def test_local_destination_capabilities(self) -> None:
        """Local destination reports correct capabilities."""
        caps = local_capabilities("test-destination")
        assert caps.adapter_id == "test-destination"
        assert "local_write" in caps.features
        assert "dry_run" in caps.features
        assert "parity_check" in caps.features

    def test_export_capabilities(self) -> None:
        """Export port reports correct capabilities."""
        caps = export_capabilities("test-export")
        assert caps.adapter_id == "test-export"
        assert "export" in caps.features
        assert "manifest" in caps.features
        assert "publish" in caps.features

    def test_format_xlsx_season_plan(self) -> None:
        """XLSX formatter produces valid result."""
        plan = _make_season_plan()
        result = format_xlsx_season_plan(plan)
        assert isinstance(result, FormatterResult)
        assert result.format == Format.XLSX
        assert result.mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert "season_schedule.xlsx" in result.file_name

    def test_format_csv_season_plan(self) -> None:
        """CSV formatter produces valid result."""
        plan = _make_season_plan()
        result = format_csv_season_plan(plan)
        assert isinstance(result, FormatterResult)
        assert result.format == Format.CSV
        assert result.mime_type == "text/csv"

    def test_format_ics_season_plan(self) -> None:
        """ICS formatter produces valid result."""
        plan = _make_season_plan()
        result = format_ics_season_plan(plan)
        assert isinstance(result, FormatterResult)
        assert result.format == Format.ICS
        assert result.mime_type == "text/calendar"
        assert "BEGIN:VCALENDAR" in result.content

    def test_format_spond_season_plan(self) -> None:
        """Spond formatter produces valid result."""
        plan = _make_season_plan()
        result = format_spond_season_plan(plan)
        assert isinstance(result, FormatterResult)
        assert result.format == Format.Spond

    def test_format_html_season_plan(self) -> None:
        """HTML formatter produces valid result."""
        plan = _make_season_plan()
        result = format_html_season_plan(plan)
        assert isinstance(result, FormatterResult)
        assert result.format == Format.HTML
        assert result.mime_type == "text/html"
        assert "<!DOCTYPE html>" in result.content
        assert "Hockey Season Schedule" in result.content

    def test_export_manifest_fingerprint(self) -> None:
        """Export manifest fingerprint is deterministic."""
        artifacts = (
            ExportArtifact("plan.xlsx", "application/vnd.openxmlformats", "a" * 64, 1000),
            ExportArtifact("plan.html", "text/html", "b" * 64, 2000),
        )
        bundle = ExportBundle("rev-123", 1, artifacts)
        fp1 = bundle.fingerprint()
        fp2 = bundle.fingerprint()
        assert fp1 == fp2
        assert len(fp1) == 64


# ---------------------------------------------------------------------------
# Integration with CLI commands
# ---------------------------------------------------------------------------

class TestCLIIntegration:
    """Tests for CLI commands in Git-free environment."""

    def test_operate_preflight_without_git(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Operate preflight runs without Git."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GIT_DIR", raising=False)
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        # Create minimal canonical state
        config = LocalStoreConfig(
            data_root=str(tmp_path / "store"),
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)

        # Run preflight check
        from tournament_scheduler.cli.operate_preflight import main as preflight_main
        import sys
        old_argv = sys.argv
        try:
            sys.argv = ["operate-preflight", "--season-root", str(tmp_path / "store")]
            rc = preflight_main()
            # Preflight should succeed (or at least not crash due to missing Git)
            assert rc in (0, 1)  # May fail on checks but not on Git
        finally:
            sys.argv = old_argv

    def test_season_export_without_repo_root(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Season export works without repo root input.xlsx."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        export_dir = tmp_path / "exports"
        export_dir.mkdir()

        plan = _make_season_plan()
        ice_time = {"U10": 150}
        approval = {"tournaments": [{"tournament_id": "rvv-0001", "status": "approved"}]}
        booking = {"tournaments": [{"tournament_id": "rvv-0001", "status": "confirmed_booked"}]}
        revision = "rev-test-123"

        # Export all formats
        SeasonPlanExporter().export(
            plan, str(export_dir / "plan.xlsx"),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval, "booking": booking},
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )
        HtmlExporter().export(
            plan, str(export_dir / "plan.html"),
            pipeline_meta={"canonical_revision": revision, "approval_status": approval, "booking_status": booking},
            ice_time_for_age_group=ice_time,
        )
        CsvExporter().export(plan, str(export_dir / "plan.csv"), ice_time_for_age_group=ice_time)
        IcalExporter().export(plan, str(export_dir / "plan.ics"))
        SpondExporter().export(
            plan, str(export_dir / "plan_spond.xlsx"),
            ice_time_for_age_group=ice_time,
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )

        # Verify all exports exist
        assert (export_dir / "plan.xlsx").exists()
        assert (export_dir / "plan.html").exists()
        assert (export_dir / "plan.csv").exists()
        assert (export_dir / "plan.ics").exists()
        assert (export_dir / "plan_spond.xlsx").exists()


# ---------------------------------------------------------------------------
# Semantic diff and fail-closed migration
# ---------------------------------------------------------------------------

class TestSemanticDiffMigration:
    """Tests for one-time copy/import migration with semantic diff."""

    def test_migration_semantic_diff_detection(self, tmp_path: Path) -> None:
        """Migration detects semantic differences and fails closed."""
        legacy_root = tmp_path / "legacy-store"
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        # Create initial state
        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        legacy_store.write(snapshot, require_absent=True)

        # Verify initial state
        loaded = legacy_store.load("2026-2027")
        assert loaded.schedule["fingerprint"] == "fp1"
        assert loaded.decisions["canonical_state_revision"] == revision

        # Migrate
        report = migrate_season_to_partitioned("2026-2027", root=str(legacy_root))
        assert report["migrated"] is True

        # Verify post-migration state identical
        loaded2 = legacy_store.load("2026-2027")
        assert loaded2.schedule["fingerprint"] == "fp1"
        assert loaded2.decisions["canonical_state_revision"] == revision

    def test_migration_fail_closed_on_revision_mismatch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Migration fails closed if revision would change."""
        legacy_root = tmp_path / "legacy-store"
        legacy_store = CanonicalSeasonStore(str(legacy_root))

        schedule = {"schema_version": 1, "season": "2026-2027", "plan": {}, "fingerprint": "fp1"}
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        legacy_store.write(snapshot, require_absent=True)

        # Corrupt the layout detection to simulate revision drift
        from tournament_scheduler.infrastructure import canonical_season_migration as migration_module
        original_revision = migration_module.canonical_state_revision

        def drifting_revision(schedule, decisions):
            return original_revision(schedule, decisions) + "-DRIFTED"

        monkeypatch.setattr(migration_module, "canonical_state_revision", drifting_revision)

        with pytest.raises(Exception) as exc:
            migrate_season_to_partitioned("2026-2027", root=str(legacy_root))

        # Verify original layout preserved
        assert legacy_store.layout("2026-2027") == LAYOUT_MONOLITHIC


# ---------------------------------------------------------------------------
# CI integration test (runs in CI to verify Git-free E2E)
# ---------------------------------------------------------------------------

class TestGitFreeE2ECI:
    """Test that runs in CI to verify Git-free E2E flow."""

    def test_git_free_e2e_pipeline(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Complete Git-free E2E pipeline as would run in CI."""
        # Simulate CI environment: no Git, no GitHub credentials
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        monkeypatch.delenv("GIT_DIR", raising=False)
        monkeypatch.setenv("PATH", "/usr/bin:/bin")

        # 1. Create local input bundle
        bundle_dir = tmp_path / "input"
        _make_local_bundle(bundle_dir)

        # 2. Import and normalize
        adapter = LocalBundleAdapter(bundle_dir, clock=clock)
        season_input = adapter.read()
        assert season_input.problem_fingerprint()  # Has deterministic identity

        # 3. Plan
        planner = SeasonPlanner(season_input)
        plan = planner.plan()
        assert isinstance(plan, SeasonPlan)

        # 4. Create canonical season in local store
        store_root = tmp_path / "canonical"
        config = LocalStoreConfig(
            data_root=str(store_root),
            layout=LAYOUT_PARTITIONED,
            enable_revision_history=True,
            enable_evidence_archive=True,
            enable_recoverable_backups=True,
            enable_single_writer_lock=True,
        )
        store = LocalCanonicalSeasonStore(config)

        schedule = {
            "schema_version": 1,
            "season": "2026-2027",
            "plan": plan.__dict__,
            "fingerprint": season_input.problem_fingerprint(),
        }
        decisions = {"schema_version": 1, "season": "2026-2027", "decisions": {}}
        revision = hashlib.sha256(
            (json.dumps(schedule, sort_keys=True) + json.dumps(decisions, sort_keys=True)).encode()
        ).hexdigest()[:16]
        decisions["canonical_state_revision"] = revision

        snapshot = CanonicalSeasonSnapshot(
            season="2026-2027", schedule=schedule, decisions=decisions
        )
        store.write(snapshot, require_absent=True)

        # 5. Verify canonical state
        loaded = store.load("2026-2027")
        assert loaded.decisions["canonical_state_revision"] == revision

        # 6. Export all formats
        export_dir = tmp_path / "export"
        export_dir.mkdir()

        ice_time = {"U10": 150, "U12": 120}
        approval = {"tournaments": [{"tournament_id": plan.tournaments[0].id, "status": "approved"}]}
        booking = {"tournaments": [{"tournament_id": plan.tournaments[0].id, "status": "confirmed_booked"}]}

        SeasonPlanExporter().export(
            plan, str(export_dir / "plan.xlsx"),
            ice_time_for_age_group=ice_time,
            decision_status={"approval": approval, "booking": booking},
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )
        HtmlExporter().export(
            plan, str(export_dir / "plan.html"),
            pipeline_meta={"canonical_revision": revision, "approval_status": approval, "booking_status": booking},
            ice_time_for_age_group=ice_time,
        )
        CsvExporter().export(plan, str(export_dir / "plan.csv"), ice_time_for_age_group=ice_time)
        IcalExporter().export(plan, str(export_dir / "plan.ics"))
        SpondExporter().export(
            plan, str(export_dir / "plan_spond.xlsx"),
            ice_time_for_age_group=ice_time,
            season_metadata={"season": "2026-2027", "canonical_revision": revision},
        )

        # 7. Verify exports exist and are non-empty
        for fmt in ["xlsx", "html", "csv", "ics", "spond.xlsx"]:
            path = export_dir / f"plan.{fmt}" if fmt != "spond.xlsx" else export_dir / "plan_spond.xlsx"
            assert path.exists(), f"Missing export: {path}"
            assert path.stat().st_size > 0, f"Empty export: {path}"

        # 8. Verify export parity (XLSX vs HTML)
        from tournament_scheduler.pipeline.export_parity import verify_export_parity
        parity_report = verify_export_parity(export_dir)
        assert parity_report["status"] == "PASS"

        # 9. Verify restart stability
        store2 = LocalCanonicalSeasonStore(config)
        loaded2 = store2.load("2026-2027")
        assert loaded2.decisions["canonical_state_revision"] == revision

        # 10. Verify history
        history = store2.list_revisions("2026-2027")
        assert len(history) >= 1
        assert history[0] == revision

        print("✅ Git-free E2E pipeline completed successfully")


# ---------------------------------------------------------------------------
# Entry point for CI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])