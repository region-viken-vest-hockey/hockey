"""A shortage from a period that is over needs no follow-up, but it is still counted."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.shortage_support import SEASON, make_season
from tests.test_participation_shortages import _row
from tournament_scheduler.models import SeasonPlan, Tournament
from tournament_scheduler.participation.finished_periods import last_playable_dates, with_last_playable_date
from tournament_scheduler.planning.readiness import publication_readiness
from tournament_scheduler.planning.verification import verify_final_candidate
from tournament_scheduler.rules.model import build_rules_model
from tournament_scheduler.rules.shortfall_summary import split_plan_shortfalls

NEW_YEAR = date(2027, 1, 1)


WINDOW = (date(2026, 10, 10), date(2027, 3, 14))
CHRISTMAS = {date(2026, 12, 19) + timedelta(days=offset) for offset in range(16)}
LAST = {"before_christmas": "2026-12-13", "after_christmas": "2027-03-14", "season": "2027-03-14"}


@pytest.mark.parametrize("planned", [
    [],
    # A free weekend after the last tournament can still help somebody.
    [{"date": "2026-11-14"}, {"date": "2027-02-06"}],
    # Cancelling the last tournament does not end the period.
    [{"date": "2026-11-14"}, {"date": "2026-12-13", "cancelled": True}, {"date": "2027-03-14", "cancelled": True}],
])
def test_a_period_ends_with_its_last_allowed_weekend_day_whatever_is_planned(planned):
    assert last_playable_dates(WINDOW, CHRISTMAS, NEW_YEAR, planned) == LAST


def test_a_tournament_planned_after_the_last_weekend_still_counts():
    planned = [{"date": "2026-12-16"}, {"date": "2027-03-16", "cancelled": True}]
    assert last_playable_dates(WINDOW, CHRISTMAS, NEW_YEAR, planned) == {**LAST, "before_christmas": "2026-12-16"}


def test_without_a_season_window_nothing_is_over():
    assert last_playable_dates((None, None), (), None, [{"date": "2026-11-14"}]) == {}


@pytest.mark.parametrize(("today", "open_", "finished"), [("2026-12-13", 2, None), ("2026-12-14", 1, 1), (None, 2, None)])
def test_readiness_asks_only_for_what_can_still_be_done(today, open_, finished):
    rows = [_row("Jar 1", "avoidable"), _row("Jar 1", "avoidable", half="after_christmas"),
            _row("Holmen 1", "operator_accepted", club="Holmen")]
    readiness = publication_readiness({"manual_participation_placements": with_last_playable_date(rows, LAST)}, today)
    assert readiness["reasons"][0]["count"] == open_
    counted = {item["code"]: item["count"] for item in readiness["informational_reasons"]}
    # A shortage that was accepted is counted as accepted, also when its period is over.
    assert (counted.get("completed_participation_shortfalls"), counted["settled_participation_shortfalls"]) == (finished, 1)


def test_the_verifier_dates_its_own_rows(tmp_path):
    schedule = make_season(tmp_path, "E").load(SEASON).schedule
    problem = schedule["verification_context"]["problem"]
    result = verify_final_candidate(schedule["plan"], problem, reference_date="2026-12-14")
    assert [row["last_playable_date"] for row in result["manual_participation_placements"]] == ["2026-12-13"]
    assert result["violations"] == []
    assert "participation_shortfalls" not in {item["code"] for item in result["publication_readiness"]["reasons"]}


@pytest.mark.parametrize(("as_of", "ok", "listed"), [("2026-12-28T10:00:00+00:00", True, 0), ("2026-11-15", False, 1), (None, False, 1)])
def test_the_rules_page_lists_only_what_can_still_be_done(as_of, ok, listed):
    """This plan was saved without the date, so the season window and the holidays decide."""

    plan = SeasonPlan(
        start_date=date(2026, 9, 1), end_date=date(2027, 4, 1),
        tournaments=[Tournament(date=date(2026, 11, 14), arena="Jar Isforum", age_group="U10")],
        unresolved_participation_shortfalls=[_row("Jar 1", "avoidable")],
    )
    [rule] = [item for item in build_rules_model(plan, as_of) if item["id"] == "participation_shortfalls"]
    assert rule["ok"] is ok
    assert len((rule["detail_rows"] or {"rows": []})["rows"]) == listed
    assert ("1 mangel gjelder en periode som er over" in rule["status"]) is ok


def test_the_rules_page_uses_the_date_that_the_verifier_stored():
    plan = SeasonPlan(start_date=date(2026, 9, 1), end_date=date(2027, 4, 1), unresolved_participation_shortfalls=[
        _row("Jar 1", "avoidable", last_playable_date="2026-11-14")])
    [open_rows, finished] = split_plan_shortfalls(plan, "2026-11-15")
    assert (len(open_rows), len(finished)) == (0, 1)
