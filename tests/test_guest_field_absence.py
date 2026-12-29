"""A team can drop out of a tournament whose guests make the field larger than the registered pool."""

from __future__ import annotations

import pytest

from tests.test_canonical_batch_maintenance import _promote, _tournament
from tournament_scheduler.application.canonical_season.guest_slots import (
    fill_guest_slot,
    release_guest_slot,
    reserve_guest_slot,
)
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.application.canonical_season.team_absence import record_team_absence
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.planning.verification import verify_final_candidate
from tournament_scheduler.testing.reviewed_export import build_problem_from_candidate

SEASON = "2026-2027"
ONLY = "u10-guests-20260912"


@pytest.fixture
def season(tmp_path):
    """Four registered teams, which is the whole pool, and two guests in one tournament."""
    teams = [("A", "A1"), ("B", "B1"), ("C", "C1"), ("D", "D1")]
    candidate = {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [_tournament(ONLY, "2026-09-12", "A", "Arena A", teams, "10:00")],
    }
    problem = build_problem_from_candidate(candidate)
    problem["parallel_games"] = {"U10": 4}
    problem["rounds_per_tournament"] = {"U10": 5}
    _, root = _promote(tmp_path, candidate=candidate, problem=problem)
    service = CanonicalSeasonService(root=root)
    reserve_guest_slot(service, season=SEASON, tournament_id=ONLY, count=2, actor="tester")
    for number in (1, 2):
        fill_guest_slot(service, season=SEASON, tournament_id=ONLY, slot_id=f"guest:{ONLY}:{number}",
                        external_team={"club": "Guest", "label": f"Guest {number}"}, actor="tester")
    return service


def _field_and_rounds(service):
    snapshot = service.load(SEASON)
    problem = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions)
    assert verify_final_candidate(dict(snapshot.schedule["plan"]), problem)["violations"] == []
    tournament = snapshot.schedule["plan"]["tournaments"][0]
    return len(tournament["teams"]), max(game["round_number"] for game in tournament["games"])


def _absent(service, confirm=None):
    return record_team_absence(service, season=SEASON, tournament_id=ONLY, team="D1", reason="Ill",
                               confirm=confirm, actor="tester")


def _release(service, number=1):
    release_guest_slot(service, season=SEASON, tournament_id=ONLY, slot_id=f"guest:{ONLY}:{number}", actor="tester")


def test_one_registered_team_can_be_absent(season):
    preview = _absent(season)
    assert preview["can_apply"] is True, preview["blocked_by"]
    assert _absent(season, preview["confirm"])["applied"] is True
    assert _field_and_rounds(season) == (5, 5)


def test_one_filled_guest_place_can_be_released(season):
    _release(season)
    assert _field_and_rounds(season) == (5, 5)


def test_the_absence_and_the_release_can_both_happen(season):
    _absent(season, _absent(season)["confirm"])
    _release(season)
    assert _field_and_rounds(season) == (4, 3)
