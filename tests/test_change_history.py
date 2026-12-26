"""``change_history``: what was changed, when, by whom and why, from the canonical ledger."""

from __future__ import annotations

import pytest

from tests.local_api_support import SEASON, TID
from tests.test_operate_change_preview import OTHER, SWAP, _files, operate  # noqa: F401
from tournament_scheduler.local_api.capability_executor import UnsupportedReason


@pytest.fixture
def history(operate):  # noqa: F811
    runner, service, workspace = operate
    service.move_tournament(season=SEASON, tournament_id=TID, start_time="11:00", actor="anna", note="Later ice")
    service.batch_maintenance(season=SEASON, operations=[SWAP], scope=[TID, OTHER], request_id="req-swap",
                              actor="bo", note="Swap after a club asked")
    service.add_request_constraint(
        season=SEASON, type="team_unavailable", teams=[{"club": "E", "label": "E1", "age_group": "U10"}],
        date_from="2026-10-10", date_to="2026-10-10", note="E1 is away", request_id="req-away", actor="anna")

    def ask(**arguments):
        return runner.execute("change_history", {"season": SEASON, **arguments})

    return ask, workspace


def test_the_latest_change_comes_first_with_who_when_and_why(history):
    ask, workspace = history
    before = _files(workspace)
    answer = ask().result
    assert _files(workspace) == before
    assert [(e["request_id"], e["by"]) for e in answer["entries"]] == [
        ("req-away", ["anna"]), ("req-swap", ["bo"]), (None, ["anna"])]
    assert all(e["recorded_at"] for e in answer["entries"])
    moved = answer["entries"][-1]
    assert moved["reason"] == ["Later ice"]
    assert moved["changes"] == [
        {"op": "move", "tournament_id": TID, "from": {"start_time": "10:00"}, "to": {"start_time": "11:00"}}]
    assert answer["entries"][1]["changes"] == [SWAP]
    asked = answer["entries"][0]["requests"][0]
    assert (asked["type"], asked["satisfied"], asked["date_from"]) == ("team_unavailable", True, "2026-10-10")


def test_a_tournament_or_a_team_selects_what_concerns_it(history):
    ask, _ = history
    assert [e["request_id"] for e in ask(tournament_id=OTHER).result["entries"]] == ["req-swap"]
    by_team = ask(team="e1").result["entries"]
    assert [e["request_id"] for e in by_team] == ["req-away", "req-swap"]
    assert ask(team="Nobody").result["entries"] == []
    # A protected date is listed under its tournament id, which is not a team.
    assert ask(team=TID).result["entries"] == []


def test_only_open_requests_and_a_limit(history):
    ask, _ = history
    assert ask(open_only=True).result["matching"] == 0
    limited = ask(limit=1).result
    assert (limited["matching"], len(limited["entries"])) == (3, 1)


@pytest.mark.parametrize("wrong", [{"tournament_id": "nope"}, {"limit": 0}, {"limit": 51}, {"team": " "}])
def test_a_wrong_question_is_refused_with_the_reason(history, wrong):
    result = history[0](**wrong)
    assert result.success is False and result.error is UnsupportedReason.REFUSED and result.detail
