"""Read-only lookups an assistant can use in ``operate``, on open and sealed seasons."""

from __future__ import annotations

import pytest

from tests.local_api_support import SEASON, TID, make_app, make_workspace
from tournament_scheduler.local_api.capability_executor import (
    NEXT_STEPS, UnsupportedReason, create_readiness_first_executor, unsupported_to_error,
)

TEAM = "A1"
LOOKUPS = {
    "constraints": {"season": SEASON, "tournament_id": TID},
    "booking_status": {"season": SEASON},
    "move_candidates": {"season": SEASON, "tournament_ids": [TID]},
    "replacement_candidates": {"season": SEASON, "tournament_id": TID, "replace_team_label": TEAM},
    "shortage_candidates": {"season": SEASON, "age_group": "U10"},
    "request_preview": {"season": SEASON, "type": "team_unavailable", "date_from": "2026-09-12",
                        "teams": [{"club": "A", "label": TEAM}]},
}


@pytest.fixture
def operate(tmp_path):
    workspace = make_workspace(tmp_path)
    app, service = make_app(workspace)
    runner = create_readiness_first_executor(
        tool_registry=app.operate.tools, readiness_check=app.operate.readiness, season=SEASON,
        operator="op", provider_configured=False)
    return runner, service, workspace


def _files(workspace):
    return {p: p.read_bytes() for p in sorted((workspace / "season").rglob("*")) if p.is_file()}


@pytest.mark.parametrize("sealed", [False, True])
@pytest.mark.parametrize("name", sorted(LOOKUPS))
def test_lookups_answer_without_writing(operate, monkeypatch, name, sealed):
    runner, service, workspace = operate
    if sealed:
        monkeypatch.setattr(service, "season_lifecycle_report",
                            lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})
    before = _files(workspace)
    result = runner.execute(name, LOOKUPS[name])
    assert result.success is True, result.detail
    assert result.result["season"] == SEASON
    assert _files(workspace) == before


def test_lookup_gives_the_same_answer_as_the_season_service(operate):
    runner, service, _ = operate
    answer = runner.execute("booking_status", LOOKUPS["booking_status"]).result
    report = service.booking_status_report(season=SEASON)
    assert answer["counts"] == report["counts"]
    assert [(t["tournament_id"], t["status"]) for t in answer["tournaments"]] == [
        (t["tournament_id"], t["status"]) for t in report["tournaments"]]


@pytest.mark.parametrize(("name", "arguments", "problem"), [
    ("move_candidates", {"season": SEASON}, "tournament_ids is required"),
    ("move_candidates", {"season": SEASON, "tournament_ids": TID}, "of type array"),
    ("move_candidates", {"season": SEASON, "tournament_ids": []}, "1 to 10"),
    ("replacement_candidates", {"season": SEASON, "tournament_id": TID, "replace_team_label": TEAM, "legal_only": "yes"}, "of type boolean"),
    ("request_preview", {"season": SEASON, "type": "minimum_gap", "teams": [{"label": TEAM}]}, "club is required"),
    ("request_preview", {"season": SEASON, "type": "minimum_gap", "teams": [{"club": "A", "label": TEAM}],
                         "min_days": True}, "of type integer"),
    ("booking_status", {"season": SEASON, "apply": "true"}, "apply is not an argument"),
    ("move_preview", {"season": SEASON, "tournament_id": TID, "dimension": "roster", "value": "x",
                      "expected_revision": "r", "timezone": "Europe/Oslo"}, "must be one of"),
])
def test_wrong_arguments_are_named_and_never_reach_the_season(operate, name, arguments, problem):
    result = operate[0].execute(name, arguments)
    assert result.error is UnsupportedReason.INVALID_ARGUMENTS
    assert problem in result.detail


def test_an_unknown_tournament_is_a_refusal_not_a_fault(operate):
    result = operate[0].execute("move_candidates", {"season": SEASON, "tournament_ids": ["no-such-tournament"]})
    assert result.error is UnsupportedReason.REFUSED
    assert "no-such-tournament" in result.detail


def test_every_refusal_says_what_to_do_next():
    assert set(NEXT_STEPS) == set(UnsupportedReason)
    assert "move_candidates" in unsupported_to_error(UnsupportedReason.SEASON_SEALED, "")["next_step"]
