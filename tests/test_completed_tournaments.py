"""Completed tournaments are dropped from action projections only.

The reference day is the export as-of timestamp, never the wall clock.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.pipeline.stage4_export import run
from tournament_scheduler.planning.completion import is_completed, reference_day, split_completed
from tournament_scheduler.planning.derived_state import publication_readiness_with_plan_placements
from tournament_scheduler.planning.readiness import publication_readiness
from tests.test_stage4_export import _make_plan_dict, _write_input_workbook

AS_OF = "2026-12-14T12:07:00+00:00"


def test_is_completed_is_strictly_before_the_as_of_day():
    assert is_completed("2026-12-13", AS_OF)
    assert not is_completed("2026-12-14", AS_OF)
    assert not is_completed("2026-12-20", AS_OF)
    # Undated, unparseable or no reference never counts as completed.
    assert not is_completed("", AS_OF)
    assert not is_completed("not-a-date", AS_OF)
    assert not is_completed("2020-01-01", None)
    assert reference_day(date(2026, 1, 2)) == date(2026, 1, 2)


def test_split_completed_preserves_order():
    rows = [{"date": "2026-10-01"}, {"date": "2027-01-01"}, {"id": "undated"}]
    actionable, completed = split_completed(rows, AS_OF)
    assert completed == [{"date": "2026-10-01"}]
    assert actionable == [{"date": "2027-01-01"}, {"id": "undated"}]


def _result(**fields):
    return {"violations": [], **fields}


def test_readiness_counts_only_future_dated_manual_findings():
    result = _result(
        manual_external_conflict_placements=[
            {"tournament_id": "past", "date": "2026-11-01"},
            {"tournament_id": "future", "date": "2027-01-10"},
        ]
    )
    readiness = publication_readiness(result, AS_OF)
    assert {"code": "external_calendar_conflicts", "count": 1} in readiness["reasons"]
    assert {"code": "completed_external_calendar_conflicts", "count": 1} in readiness["informational_reasons"]
    # The verifier result itself is untouched: completed facts stay in verification.
    assert len(result["manual_external_conflict_placements"]) == 2


def test_readiness_without_reference_date_is_unchanged():
    result = _result(manual_external_conflict_placements=[{"tournament_id": "t", "date": "2020-01-01"}])
    assert publication_readiness(result)["reasons"] == [{"code": "external_calendar_conflicts", "count": 1}]


def test_past_unplaced_obligation_does_not_block_by_itself():
    """Audit decision: a past unplaced tournament is historical debt (informational)."""
    plan = {"unresolved_tournament_placements": [{"id": "u1", "date": "2026-10-17"}]}
    readiness = publication_readiness_with_plan_placements(_result(), plan, AS_OF)
    assert readiness["status"] == "PUBLISHABLE"
    assert readiness["publishable"] is True
    assert readiness["informational_reasons"] == [
        {"code": "completed_tournament_placement_shortfall", "count": 1}
    ]


def test_future_or_undated_unplaced_obligation_still_blocks():
    plan = {"unresolved_tournament_placements": [{"id": "a", "date": "2027-01-10"}, {"id": "b"}, {"id": "c", "date": "2026-10-17"}]}
    readiness = publication_readiness_with_plan_placements(_result(), plan, AS_OF)
    assert readiness["status"] == "REVIEW_REQUIRED"
    assert {"code": "tournament_placement_shortfall", "count": 2} in readiness["reasons"]
    assert {"code": "completed_tournament_placement_shortfall", "count": 1} in readiness["informational_reasons"]


def test_season_level_hosting_obligations_stay_blocking():
    """Undated club x age-group hosting obligations are not a completed date."""
    readiness = publication_readiness(
        _result(unresolved_hosting_obligations=[{"club": "Jar", "age_group": "U10"}]), AS_OF
    )
    assert {"code": "unresolved_hosting", "count": 1} in readiness["reasons"]


def _export(tmp_path: Path, as_of: str, name: str) -> str:
    state = PipelineState(tmp_path / f"pipeline-{name}")
    input_path = tmp_path / "input.xlsx"
    _write_input_workbook(input_path, {})
    state.write_stage(
        StageName.CONFIG,
        {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
        status=StageStatus.DONE,
    )
    plan = _make_plan_dict()
    plan["plan"]["unresolved_external_conflicts"] = [
        {
            "tournament_id": "t-conflict",
            "host_club": "Kongsberg",
            "age_group": "U10",
            "date": "2025-10-05",
            "reason": "overlapper ekstern booking",
            "category": "manual_external_conflict",
        }
    ]
    result = run(
        plan,
        state,
        export_dir=str(tmp_path / f"export-{name}"),
        timestamped_export=False,
        build_timestamp=as_of,
    )
    files = result["output_files"]
    return Path(files["manual_schedule"]).read_text(encoding="utf-8") if "manual_schedule" in files else ""


def test_manual_page_lists_future_and_omits_completed(tmp_path):
    before = _export(tmp_path, "2025-09-01T10:00:00+00:00", "before")
    assert "t-conflict" in before

    after = _export(tmp_path, "2025-12-01T10:00:00+00:00", "after")
    # Nothing actionable remains once the date has passed: no page at all.
    assert "t-conflict" not in after


def test_manual_page_is_deterministic_for_a_given_as_of(tmp_path):
    first = _export(tmp_path, "2025-09-01T10:00:00+00:00", "one")
    second = _export(tmp_path, "2025-09-01T10:00:00+00:00", "two")
    assert first == second
