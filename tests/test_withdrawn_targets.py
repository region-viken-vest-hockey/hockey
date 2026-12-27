"""A team that has left its age group needs no more tournaments; its club's other teams still do."""

from __future__ import annotations

from tournament_scheduler.participation.shortages import club_shortages
from tournament_scheduler.participation.targets import evaluate_participation
from tournament_scheduler.participation.withdrawals import build_withdrawal_records, project_into_problem

TEAMS = [{"club": "Jutul", "label": label, "age_group": "U7"} for label in ("Grønn", "Hvit")]
PROBLEM = {
    "teams": TEAMS,
    "christmas_split_date": "2026-12-25",
    "participation_targets_by_age_group": {"U7": {"before_christmas": 1, "after_christmas": 2}},
}


def _tournament(tid, day, *labels):
    return {"id": tid, "date": day, "age_group": "U7",
            "teams": [team for team in TEAMS if team["label"] in labels]}


BOTH_BEFORE = _tournament("a", "2026-11-01", "Grønn", "Hvit")
HVIT_TWICE = [_tournament("b", "2027-01-10", "Hvit"), _tournament("c", "2027-02-10", "Hvit")]


def _shortages(tournaments, *, reconciled=True):
    records = build_withdrawal_records(
        team=TEAMS[0], tournament_ids=["b"], request_id="r", actor="t", note="", created_at="2026-12-27",
        source_revision="x", effective_from="2027-01-10") if reconciled else []
    evaluation = evaluate_participation({"tournaments": tournaments}, project_into_problem(PROBLEM, records=records))
    rows = [{**row, "half": row["scope"]} for row in evaluation.deviations if row["direction"] == "under_target"]
    return {row["scope"]: row["missing"] for row in club_shortages(rows)}, evaluation


def test_a_team_that_left_is_not_missing_tournaments():
    left, evaluation = _shortages([BOTH_BEFORE, *HVIT_TWICE])
    assert left == {}
    assert {pool["registered_team_count"] for pool in evaluation.club_pools} == {1}

    still_registered, _ = _shortages([BOTH_BEFORE, *HVIT_TWICE], reconciled=False)
    assert still_registered == {"after_christmas": 2, "season": 2}


def test_the_clubs_other_team_still_counts():
    left, _ = _shortages([BOTH_BEFORE, HVIT_TWICE[0]])
    assert left == {"after_christmas": 1, "season": 1}


def test_tournaments_played_before_leaving_are_kept():
    _, evaluation = _shortages([BOTH_BEFORE, *HVIT_TWICE])
    [row] = [team for team in evaluation.teams if team["label"] == "Grønn"]
    assert (row["season_actual"], row["season_target"]) == (1, 1)
