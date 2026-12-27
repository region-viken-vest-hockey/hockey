"""A shortage from a period that has been played needs no follow-up, but it is still counted."""

from __future__ import annotations

from datetime import date

import pytest

from tests.shortage_support import SEASON, make_season
from tests.test_participation_shortages import _row
from tournament_scheduler.models import SeasonPlan, Tournament
from tournament_scheduler.participation.played_periods import last_tournament_dates, with_last_tournament_date
from tournament_scheduler.planning.readiness import publication_readiness
from tournament_scheduler.planning.verification import verify_final_candidate
from tournament_scheduler.rules.model import build_rules_model

NEW_YEAR = date(2027, 1, 1)


def _tournament(day: str, age_group: str = "U10", **extra):
    return {"date": day, "age_group": age_group, **extra}


def test_each_period_ends_with_its_last_active_tournament():
    last = last_tournament_dates([
        _tournament("2027-02-06"), _tournament("2026-11-14"), _tournament("2026-12-19", cancelled=True),
        _tournament("2027-01-16", "U9"),
    ], NEW_YEAR)
    assert last == {
        ("U10", "before_christmas"): "2026-11-14", ("U10", "after_christmas"): "2027-02-06", ("U10", "season"): "2027-02-06",
        # Without a tournament the period lasts until the calendar ends it.
        ("U9", "before_christmas"): "2026-12-31", ("U9", "after_christmas"): "2027-01-16", ("U9", "season"): "2027-01-16",
    }


@pytest.mark.parametrize(("today", "open_", "played"), [("2026-11-14", 2, None), ("2026-11-15", 1, 1), (None, 2, None)])
def test_readiness_asks_only_for_what_can_still_be_done(today, open_, played):
    rows = with_last_tournament_date(
        [_row("Jar 1", "avoidable"), _row("Jar 1", "avoidable", half="after_christmas")],
        [_tournament("2026-11-14"), _tournament("2027-02-06")], NEW_YEAR)
    readiness = publication_readiness({"manual_participation_placements": rows}, today)
    assert readiness["reasons"][0]["count"] == open_
    counted = {item["code"]: item["count"] for item in readiness["informational_reasons"]}
    assert counted.get("completed_participation_shortfalls") == played


def test_the_verifier_dates_its_own_rows(tmp_path):
    schedule = make_season(tmp_path, "E").load(SEASON).schedule
    problem = schedule["verification_context"]["problem"]
    result = verify_final_candidate(schedule["plan"], problem, reference_date="2026-10-19")
    assert [row["last_tournament_date"] for row in result["manual_participation_placements"]] == ["2026-10-18"]
    assert result["violations"] == []
    assert "participation_shortfalls" not in {item["code"] for item in result["publication_readiness"]["reasons"]}


@pytest.mark.parametrize(("as_of", "ok", "listed"), [("2026-11-15T10:00:00+00:00", True, 0), ("2026-11-01", False, 1), (None, False, 1)])
def test_the_rules_page_lists_only_what_can_still_be_done(as_of, ok, listed):
    plan = SeasonPlan(
        start_date=date(2026, 9, 1), end_date=date(2027, 4, 1),
        tournaments=[Tournament(date=date(2026, 11, 14), arena="Jar Isforum", age_group="U10")],
        unresolved_participation_shortfalls=[_row("Jar 1", "avoidable")],
    )
    [rule] = [item for item in build_rules_model(plan, as_of) if item["id"] == "participation_shortfalls"]
    assert rule["ok"] is ok
    assert len((rule["detail_rows"] or {"rows": []})["rows"]) == listed
    assert ("1 mangel gjelder en periode der alle turneringene er spilt" in rule["status"]) is ok
