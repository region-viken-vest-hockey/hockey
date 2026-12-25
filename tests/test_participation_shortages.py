"""One club, age group and period is one shortage, with its state kept apart from the others."""

from __future__ import annotations

import pytest

from tournament_scheduler.participation.shortages import club_shortages, count_by_avoidability, open_shortages
from tournament_scheduler.planning.derived_state import reconcile_plan_derived_state
from tournament_scheduler.planning.readiness import publication_readiness
from tournament_scheduler.rules.shortfall_summary import participation_shortfall_status
from tournament_scheduler.season.finding_resolution import classify_finding_resolution


def _row(label: str, avoidability: str | None, *, half: str = "before_christmas", club: str = "Jar", **extra) -> dict:
    row = {"club": club, "label": label, "age_group": "U10", "actual": "2", "target": "3", "half": half, **extra}
    return {**row, "avoidability": avoidability} if avoidability else row


def _readiness(*rows: dict) -> dict:
    return publication_readiness({"manual_participation_placements": list(rows)})


def test_teams_of_one_club_are_one_shortage_and_periods_stay_apart():
    shortages = club_shortages(
        [
            _row("Jar 1", "bounded_search_exhausted"),
            _row("Jar 2", "bounded_search_exhausted"),
            _row("Jar 1", "proven_infeasible", half="after_christmas"),
        ]
    )

    assert [(item["scope"], item["missing"]) for item in shortages] == [
        ("after_christmas", 1),
        ("before_christmas", 2),
    ]
    assert count_by_avoidability(shortages) == {"bounded_search_exhausted": 1, "proven_infeasible": 1}


def test_the_club_pool_decides_how_many_places_are_missing():
    pool = {"club_pool_deviation": -1}
    rows = [_row("Jar 1", "avoidable", club_pool=pool), _row("Jar 2", "avoidable", club_pool=pool)]
    assert club_shortages(rows)[0]["missing"] == 1


def test_uneven_siblings_are_not_a_shortage():
    assert club_shortages([_row("Jar 1", "avoidable", counts_as_unresolved_shortfall=False)]) == []


@pytest.mark.parametrize("other", ["proven_infeasible", "operator_accepted"])
def test_a_group_with_one_open_team_stays_open(other):
    shortages = club_shortages([_row("Jar 1", other), _row("Jar 2", "avoidable")])
    assert [item["avoidability"] for item in open_shortages(shortages)] == ["avoidable"]


@pytest.mark.parametrize("state", ["avoidable", "bounded_search_exhausted", None])
def test_readiness_blocks_on_avoidable_exhausted_and_unclassified(state):
    readiness = _readiness(_row("Jar 1", state))
    assert readiness["publishable"] is False
    assert readiness["reasons"][0]["by_avoidability"] == {state or "bounded_search_exhausted": 1}


@pytest.mark.parametrize("state", ["proven_infeasible", "operator_accepted"])
def test_readiness_reports_settled_shortages_without_blocking(state):
    readiness = _readiness(_row("Jar 1", state))
    assert readiness["publishable"] is True
    assert readiness["informational_reasons"][0]["by_avoidability"] == {state: 1}


def test_rules_headline_separates_open_from_settled():
    settled, status = participation_shortfall_status([_row("Jar 1", "proven_infeasible")])
    assert settled is True
    assert status == "Oppfylt. 1 mangel kan ikke dekkes med de turneringene som finnes"

    settled, status = participation_shortfall_status(
        [_row("Jar 1", "bounded_search_exhausted"), _row("Skien 1", "operator_accepted", club="Skien")]
    )
    assert settled is False
    assert status == "1 avvik: Jar 1 (2/3, før jul). 1 mangel er godkjent av operatør"


def test_exported_rows_keep_the_verified_state():
    plan = {"tournaments": [], "unresolved_participation_shortfalls": []}
    reconcile_plan_derived_state(plan, {"manual_participation_placements": [_row("Jar 1", "proven_infeasible")]})
    assert plan["unresolved_participation_shortfalls"][0]["avoidability"] == "proven_infeasible"


@pytest.mark.parametrize(
    ("finding", "blocking"),
    [
        ({"avoidability": "proven_infeasible"}, False),
        ({"avoidability": "bounded_search_exhausted"}, True),
        ({"avoidability": "avoidable"}, True),
        ({"avoidability": "operator_accepted", "accepted": True, "acceptance_id": "a"}, False),
        ({"avoidability": "avoidable", "accepted": False, "acceptance_id": "a", "acceptance_stale": True}, True),
    ],
)
def test_finding_blocks_only_while_something_remains_to_decide(finding, blocking):
    resolution = classify_finding_resolution({"code": "participation_deviation", "scope": "season", **finding})
    assert resolution["blocking"] is blocking
