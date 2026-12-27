"""One tournament is cancelled in one step: a preview with a code, then the same call with that code."""

from __future__ import annotations

import pytest

from tests.shortage_support import SEASON, THIRD, files, make_season
from tournament_scheduler.application.canonical_season.approvals import approve_tournament
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.cancel_tournament import cancel_tournament
from tournament_scheduler.application.canonical_season.cancellation import cancelled_for_good
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.change_protections import protection_violations


def _batch(service, operation, **options):
    return batch_maintenance(service, season=SEASON, operations=[operation], scope=[THIRD], request_id="other",
                             actor="tester", **options)


def _reviewed(service, operation):
    """Apply one operation with the consequences that its preview shows."""
    review = _batch(service, operation, dry_run=True)["verdict"]["review"]
    return _batch(service, operation, accept_reviewed_consequences=review["token"], accept_regression_reason="reviewed")


def _cancel(service, confirm=None, reason="The rink is ill staffed"):
    return cancel_tournament(service, season=SEASON, tournament_id=THIRD, reason=reason, confirm=confirm, actor="tester")


@pytest.fixture
def season(tmp_path):
    """The tournament was moved on request and approved, so it is protected twice."""
    service = make_season(tmp_path)
    _batch(service, {"op": "move", "tournament_id": THIRD, "date": "2026-10-17"})
    approve_tournament(service, season=SEASON, tournament_id=THIRD, actor="tester")
    return service


def test_the_preview_writes_nothing_and_its_code_cancels_the_tournament(season):
    before = files(season)
    preview = _cancel(season)
    assert files(season) == before
    assert (preview["can_apply"], preview["applied"], preview["approval_withdrawn"]) == (True, False, True)
    assert [item["field"] for item in preview["earlier_changes_set_aside"]] == ["date"]
    assert {(team["label"], team["before"] - team["after"]) for team in preview["teams"]} == {
        ("C1", 1), ("C2", 1), ("D1", 1), ("D2", 1)}

    assert _cancel(season, confirm=preview["confirm"])["applied"] is True
    after = season.load(SEASON)
    tournament = next(t for t in after.schedule["plan"]["tournaments"] if t["id"] == THIRD)
    assert (tournament["cancelled"], tournament["cancellation_reason"]) == (True, "The rink is ill staffed")
    assert after.decisions["decisions"][THIRD]["status"] == "pending_review"
    assert after.decisions["decisions"][THIRD]["placement_locked"] is False
    assert cancelled_for_good(after.schedule["plan"], after.decisions) == {THIRD}
    assert protection_violations(after.schedule["plan"], after.decisions) == []


def test_a_code_from_another_preview_is_refused(season):
    code = _cancel(season)["confirm"]
    before = files(season)
    with pytest.raises(SeasonStateError, match="does not match"):
        _cancel(season, confirm=code, reason="Another reason")
    with pytest.raises(SeasonStateError, match="Say why"):
        _cancel(season, confirm=code, reason=" ")
    assert files(season) == before


def test_an_ordinary_batch_still_cannot_cancel_an_approved_tournament(season):
    report = _batch(season, {"op": "cancel", "tournament_id": THIRD, "reason": "hold back"}, dry_run=True)
    assert "final candidate violates an approval/lock" in report["refusal_reasons"]


def test_a_restored_tournament_keeps_its_earlier_change_and_is_no_longer_cancelled_for_good(season):
    _cancel(season, confirm=_cancel(season)["confirm"])
    _reviewed(season, {"op": "restore", "tournament_id": THIRD, "reason": "The rink is open"})
    back = season.load(SEASON)
    assert cancelled_for_good(back.schedule["plan"], back.decisions) == set()
    moved = _batch(season, {"op": "move", "tournament_id": THIRD, "date": "2026-10-18"}, dry_run=True)
    assert moved["verdict"]["checks"]["change_protection_acceptable"] is False

    # Held back until something is settled is not the same as cancelled for good.
    _reviewed(season, {"op": "cancel", "tournament_id": THIRD, "reason": "hold back"})
    held = season.load(SEASON)
    assert cancelled_for_good(held.schedule["plan"], held.decisions) == set()


def test_the_command_says_what_happens_and_what_is_left_to_do(season, capsys):
    command = ["season", "cancel-tournament", "--season", SEASON, "--root", str(season.store.root),
               "--tournament-id", THIRD, "--reason", "No ice"]
    assert main(command) == 0
    preview = capsys.readouterr().out
    assert "Nothing is changed yet" in preview and "C1 (1 tournaments this season, now 0)" in preview
    code = preview.split("--confirm ")[1].split()[0]
    assert main([*command, "--confirm", code]) == 0
    done = capsys.readouterr().out
    assert done.startswith(f"Cancelled {THIRD}") and "Publish the season" in done
    assert main([*command, "--confirm", code]) == 1
    assert "already cancelled" in capsys.readouterr().out
