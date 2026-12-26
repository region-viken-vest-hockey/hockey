"""``change_preview``: one or several changes checked together, never written."""

from __future__ import annotations

import copy

import pytest

from tests.local_api_support import SEASON, TID, make_app
from tests.test_season_state import _candidate, _stage_plan
from tournament_scheduler.application.canonical_season.store_facade import promote_from_stage3
from tournament_scheduler.local_api.capability_executor import UnsupportedReason, create_readiness_first_executor
from tournament_scheduler.pipeline.state import PipelineState

OTHER = "u10-e-20260920"
SWAP = {"op": "swap_participants", "tournament_a": TID, "team_a": "D1", "tournament_b": OTHER, "team_b": "H1"}
MOVE = {"op": "move", "tournament_id": OTHER, "date": "2026-09-27"}


@pytest.fixture
def operate(tmp_path):
    """Two U10 tournaments with four different clubs each."""
    candidate = _candidate()
    second = copy.deepcopy(candidate["tournaments"][0])
    names = dict(zip("ABCD", "EFGH", strict=True))
    second.update(id=OTHER, date="2026-09-20", arena="Arena E", host_club="E")
    second["teams"] = [{**team, "club": names[team["club"]], "label": names[team["club"]] + "1"}
                       for team in second["teams"]]
    for game in second["games"]:
        game["home"], game["away"] = names[game["home"][0]] + "1", names[game["away"][0]] + "1"
    candidate["tournaments"].append(second)
    work, workspace = tmp_path / ".pipeline", tmp_path / "ws"
    workspace.mkdir()
    _stage_plan(PipelineState(work), candidate)
    promote_from_stage3(work_dir=work, root=workspace / "season", actor="tester")
    app, service = make_app(workspace)
    runner = create_readiness_first_executor(
        tool_registry=app.operate.tools, readiness_check=app.operate.readiness, season=SEASON,
        operator="op", provider_configured=False)
    return runner, service, workspace


def _ask(operate, *changes, revision=None):
    runner, service, _ = operate
    revision = revision or service.load(SEASON).decisions["canonical_state_revision"]
    return runner.execute("change_preview",
                          {"season": SEASON, "expected_revision": revision, "changes": list(changes)})


def _files(workspace):
    return {p: p.read_bytes() for p in sorted((workspace / "season").rglob("*")) if p.is_file()}


@pytest.mark.parametrize("sealed", [False, True])
def test_several_changes_get_the_answer_of_the_canonical_dry_run(operate, monkeypatch, sealed):
    _, service, workspace = operate
    if sealed:
        monkeypatch.setattr(service, "season_lifecycle_report",
                            lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})
    before = _files(workspace)
    result = _ask(operate, SWAP, MOVE)
    assert result.success is True, result.detail
    answer = result.result
    assert _files(workspace) == before
    direct = service.batch_maintenance(
        season=SEASON, operations=[SWAP, MOVE], scope=[TID, OTHER], request_id="direct-check", dry_run=True)
    assert answer["changed_tournament_ids"] == sorted([TID, OTHER]) == direct["changed_tournament_ids"]
    assert answer["verdict"]["checks"] == direct["verdict"]["checks"]
    assert answer["verdict"]["blockers"] == direct["verdict"]["blockers"]
    assert [move["new_placement"]["date"] for move in answer["changes"]["moves"]] == ["2026-09-27"]
    assert set(answer["changes"]) == {"moves", "swaps"}


def test_a_change_that_breaks_an_accepted_request_is_blocked_with_the_reason(operate):
    _, service, _ = operate
    service.add_request_constraint(
        season=SEASON, type="team_unavailable", teams=[{"club": "H", "label": "H1", "age_group": "U10"}],
        date_from="2026-09-12", date_to="2026-09-12", note="Away that weekend", request_id="req-h1", actor="tester")
    answer = _ask(operate, SWAP).result
    assert answer["verdict"]["status"] == "blocked"
    assert answer["verdict"]["checks"]["request_constraints_acceptable"] is False
    assert any("H1" in reason for reason in answer["reasons"])


def test_a_team_that_does_not_play_there_is_blocked_not_a_fault(operate):
    answer = _ask(operate, {"op": "remove_participant", "tournament_id": TID, "remove_team": "Z9"}).result
    assert answer["verdict"]["applicable"] is False
    assert "Z9" in " ".join(answer["verdict"]["blockers"])


def test_an_old_revision_is_refused(operate):
    result = _ask(operate, MOVE, revision="old-revision")
    assert result.error is UnsupportedReason.REFUSED
    assert result.detail.startswith("stale_revision")


@pytest.mark.parametrize(("change", "problem"), [
    ({"op": "publish", "tournament_id": TID}, "must be one of"),
    ({**MOVE, "apply": "yes"}, "apply is not an argument"),
    ({**MOVE, "team_a": "D1"}, "team_a does not belong to move"),
    ({"op": "replace_participant", "tournament_id": TID, "remove_team": "D1"}, "needs add_team"),
    ({**MOVE, "date": "27.09.2026"}, "YYYY-MM-DD"),
    ({**MOVE, "arena": " "}, "non-empty text"),
    ("move it", "of type object"),
])
def test_a_wrong_change_is_named(operate, change, problem):
    result = _ask(operate, change)
    assert result.success is False
    assert problem in result.detail
