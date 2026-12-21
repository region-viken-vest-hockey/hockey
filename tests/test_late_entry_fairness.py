"""Late-entry teams are pro-rated: no deficit for the half before they entered."""

from __future__ import annotations

from tournament_scheduler.participation.club_age_group_fairness import (
    build_club_age_group_participation_report,
)
from tournament_scheduler.participation.late_entry import project_late_entries_into_problem
from tournament_scheduler.participation.targets import (
    resolve_half_target,
    resolve_season_target,
)

SPLIT = "2027-01-01"
TARGETS = {"U9": {"before_christmas": 3, "after_christmas": 4}}
OLD = ("Frisk", "Frisk 1", "U9")
NEW = ("Jar", "Jar 1", "U9")


def _problem(entry: str | None = "2026-12-27", **extra) -> dict:
    base = {
        "christmas_split_date": SPLIT,
        "start_date": "2026-09-01",
        "participation_targets_by_age_group": TARGETS,
        "teams": [
            {"club": OLD[0], "label": OLD[1], "age_group": "U9"},
            {"club": NEW[0], "label": NEW[1], "age_group": "U9"},
        ],
        **extra,
    }
    additions = (
        [{"club": NEW[0], "label": NEW[1], "age_group": "U9", "effective_from": entry}] if entry else []
    )
    return project_late_entries_into_problem(base, {"verification_context": {"registered_team_additions": additions}})


def test_late_team_has_no_before_christmas_target_and_after_half_is_unchanged():
    problem = _problem()
    assert resolve_half_target(NEW, problem, "before_christmas") == 0
    assert resolve_half_target(NEW, problem, "after_christmas") == 4
    assert resolve_season_target(NEW, problem) == 4
    # Existing teams keep their full targets.
    assert resolve_half_target(OLD, problem, "before_christmas") == 3
    assert resolve_season_target(OLD, problem) == 7


def test_team_entering_after_the_split_is_prorated_but_entry_before_split_is_not():
    # Entered 1 Dec: 31 of 122 days of the before half remain -> 3 * 31/122 rounds to 1.
    assert resolve_half_target(NEW, _problem("2026-12-01"), "before_christmas") == 1
    assert resolve_season_target(NEW, _problem("2026-12-01")) == 5
    assert resolve_half_target(NEW, _problem("2027-01-05"), "before_christmas") == 0
    assert resolve_season_target(NEW, _problem(None)) == 7
    # Unknown window start: never silently waive.
    no_start = {k: v for k, v in _problem("2026-12-01").items() if k != "start_date"}
    assert resolve_half_target(NEW, no_start, "before_christmas") == 3


def test_explicit_season_override_is_prorated_to_the_after_half():
    problem = _problem(target_tournament_count=8)
    assert resolve_half_target(NEW, problem, "before_christmas") == 0
    assert resolve_half_target(NEW, problem, "after_christmas") == 5
    assert resolve_season_target(NEW, problem) == 5
    assert resolve_season_target(OLD, problem) == 8


def test_fairness_report_marks_late_team_and_expected_participation():
    problem = _problem()
    report = build_club_age_group_participation_report(
        teams=problem["teams"],
        tournaments=[
            {"id": "a", "date": "2027-01-10", "age_group": "U9", "teams": [problem["teams"][0], problem["teams"][1]]}
        ],
        booking_states={"a": "booked"},
        targets_by_age_group=TARGETS,
        split_date=SPLIT,
        start_date="2026-09-01",
    )
    jar = next(r for r in report["rows"] if r["club"] == "Jar")
    frisk = next(r for r in report["rows"] if r["club"] == "Frisk")
    assert jar["expected_participations"] == {"before_christmas": 0, "after_christmas": 4, "unsplit": 0}
    assert frisk["expected_participations"]["before_christmas"] == 3
    assert jar["late_entry_teams"] == [
        {"team": "Jar 1", "entry_effective_from": "2026-12-27", "halves_not_counted": ["before_christmas"]}
    ]


def test_capacity_shortfall_is_reported_per_age_group_not_per_team():
    problem = _problem()
    teams = problem["teams"]
    report = build_club_age_group_participation_report(
        teams=teams,
        tournaments=[{"id": "a", "date": "2027-01-10", "age_group": "U9", "teams": teams}],
        booking_states={"a": "booked"},
        targets_by_age_group=TARGETS,
        split_date=SPLIT,
        start_date="2026-09-01",
    )
    after = report["capacity_by_age_group"]["U9"]["after_christmas"]
    assert after == {"places": 2, "demand": 8, "shortfall": 6}
    # The late team's missing before-Christmas half is not demand.
    assert report["capacity_by_age_group"]["U9"]["before_christmas"]["demand"] == 3


def test_consequence_effect_reports_no_before_christmas_shortfall_for_late_team():
    from tournament_scheduler.participation.team_schedule_quality import team_participation_effect

    problem = _problem("2027-01-05")
    empty = {"tournament_dates": []}
    effect = team_participation_effect(NEW, empty, empty, problem=problem)
    assert effect["half_targets"] == {"before_christmas": 0, "after_christmas": 4}
    assert effect["before_shortfall"] == 4  # only the after half can be missed
    old = team_participation_effect(OLD, empty, empty, problem=problem)
    assert old["before_shortfall"] == 7
