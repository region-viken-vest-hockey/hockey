"""A presentation-only republish publishes the audited export only if the public season is unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_operator_action import _passing_audit_result
from tests.test_publish_rerun_after_incomplete import SEASON, Workspace, _git
from tests.test_publish_rerun_after_incomplete import workspace as workspace  # noqa: PLC0414 - pytest fixture
from tests.test_published_season_sealing import _effective_projection, _publication_export
from tournament_scheduler.cli.pipeline_orchestrator import operator_publish
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.audit_result import write_audit_result
from tournament_scheduler.pipeline.run_manifest import RunManifest
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.publication.evidence import read_publication_evidence

FIRST, SECOND = "2026-09-28T0908", "2026-10-05T0908"


def _export(space: Workspace, export_id: str, *, style: str, booking: str = "associated") -> Path:
    directory = _publication_export(space.repo, space.season_root, export_id, _effective_projection(space.season_root))
    (directory / "season_plan.html").write_text(f"<style>{style}</style><h1>plan</h1>", encoding="utf-8")
    rows = [{"tournament_id": "rvv-1", "classification": booking}]
    (directory / "booking_reconciliation.json").write_text(json.dumps({"tournaments": rows}), encoding="utf-8")
    space.export_dir = directory
    return directory


def _make_current(space: Workspace, directory: Path, audit_id: str) -> None:
    """Make *directory* the Stage 4 export and submit its audit."""

    PipelineState(space.work_dir).write_stage(
        StageName.EXPORT,
        {"output_files": {"html": str(directory / "season_plan.html")}, "export_fingerprint": "fp"},
        status=StageStatus.DONE,
    )
    run_id = RunManifest(space.work_dir).read()["run_id"]
    audit = _passing_audit_result(export_fingerprint="fp", run_id=run_id)
    assert not write_audit_result(space.work_dir, {**audit, "audit_id": audit_id})


def _expectations(space: Workspace) -> dict:
    """Read the values from the preview, as a reviewer does."""

    preview = space.publish(dry_run=True)
    values = dict(line.split("=", 1) for line in preview.evidence if "=" in line)
    return {
        "expected_canonical_revision": values["canonical_revision"],
        "expected_export_content_sha256": values["export_content_sha256"],
        "expected_audit_id": values["audit_id"],
        "require_empty_public_delta": True,
    }


@pytest.fixture
def published(workspace, monkeypatch) -> Workspace:
    monkeypatch.setattr(
        "tournament_scheduler.pipeline.operator_action_audit._resolve_publication_scope",
        lambda **_kwargs: {"status": "ELIGIBLE"},
    )
    _make_current(workspace, _export(workspace, FIRST, style="old"), "audit-1")
    assert workspace.publish().status == "ok"
    _git(workspace.repo, "add", "season")
    _git(workspace.repo, "commit", "-q", "-m", "checkpoint")
    _git(workspace.repo, "push", "-q", "origin", "HEAD:main")
    return workspace


def test_unchanged_season_is_republished_with_a_receipt(published) -> None:
    _make_current(published, _export(published, SECOND, style="new"), "audit-2")
    expectations = _expectations(published)

    result = published.publish(**expectations)

    assert result.status == "ok", (result.summary, result.problems)
    assert "verify_status=ok" in result.evidence
    assert "audit_id=audit-2" in result.evidence
    assert "previous_run_id=run-2026-09-28T09-08" in result.evidence
    assert f"published_canonical_revision={expectations['expected_canonical_revision']}" in result.evidence
    recorded = read_publication_evidence(published.season_root, SEASON, SECOND)
    assert recorded["publication_evidence"]["audit_id"] == "audit-2"
    assert recorded["previous_publication"]["publication_evidence"]["audit_id"] == "audit-1"


def _refused(space: Workspace, reason: str, expectations: dict) -> None:
    before = space.public_commits()
    result = space.publish(**expectations)
    assert result.status == "failed"
    assert reason in result.summary
    assert space.public_commits() == before


def test_changed_booking_status_is_refused(published) -> None:
    _make_current(published, _export(published, SECOND, style="new", booking="stale"), "audit-2")
    _refused(published, "bookingstatus er endret", _expectations(published))


@pytest.mark.parametrize("field", ["start_time", "arena", "cancelled"])
def test_changed_tournament_is_refused_even_when_the_scope_is_eligible(published, field) -> None:
    directory = _export(published, SECOND, style="new")
    path = directory / "export_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    entry = next(iter(manifest["schedule_projection"].values()))
    entry[field] = {"start_time": "18:00", "arena": "Another hall", "cancelled": True}[field]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    _make_current(published, directory, "audit-2")
    _refused(published, "turneringsdata er ikke bevist uendret", _expectations(published))


@pytest.mark.parametrize("status", ["HELD", "BLOCKED", "NOT_CHECKABLE"])
def test_other_scopes_are_refused(published, monkeypatch, status) -> None:
    _make_current(published, _export(published, SECOND, style="new"), "audit-2")
    expectations = _expectations(published)
    monkeypatch.setattr(
        "tournament_scheduler.pipeline.operator_action_audit._resolve_publication_scope",
        lambda **_kwargs: {"status": status},
    )
    _refused(published, status, expectations)


def test_another_audit_or_another_current_export_is_refused(published) -> None:
    reviewed = _export(published, SECOND, style="new")
    _make_current(published, reviewed, "audit-2")
    expectations = _expectations(published)

    _refused(published, "audit-9", {**expectations, "expected_audit_id": "audit-9"})
    # A later audit is stored with the export, so the reviewed content no longer matches either.
    _make_current(published, reviewed, "audit-3")
    _refused(published, "Export content mismatch", expectations)
    expectations = {**_expectations(published), "expected_audit_id": "audit-2"}
    _refused(published, "audit-3", expectations)

    expectations["expected_audit_id"] = "audit-3"
    later = _export(published, "2026-10-06T0908", style="newer")
    _make_current(published, later, "audit-2")
    published.export_dir = reviewed
    _refused(published, "revisjonen gjelder en annen eksport", expectations)


def test_missing_published_export_or_booking_status_is_refused(published) -> None:
    directory = _export(published, SECOND, style="new")
    _make_current(published, directory, "audit-2")
    (published.repo / "export" / FIRST / "booking_reconciliation.json").unlink()
    _refused(published, "bookingstatus kan ikke sammenlignes", _expectations(published))
    (published.repo / "export" / FIRST / "export_manifest.json").unlink()
    _refused(published, "ikke den som ble publisert", _expectations(published))


@pytest.mark.parametrize(
    "flags",
    [
        ["--require-empty-public-delta"],
        ["--expected-audit-id", "a"],
        ["--expected-audit-id", "a", "--require-empty-public-delta", "--export-dir", "x"],
        ["--expected-audit-id", "a", "--expected-revision", "r", "--expected-content-sha256", "c"],
    ],
)
def test_incomplete_flags_are_refused_before_anything_runs(monkeypatch, flags) -> None:
    monkeypatch.setattr(operator_publish, "_execute_operator_publish", lambda _args: pytest.fail("must not run"))
    assert main(["operator", "publish", *flags]) == 1
