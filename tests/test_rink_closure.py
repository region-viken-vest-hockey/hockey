"""A closed rink stops tournaments in that rink on those days, and nothing else."""

from __future__ import annotations

from datetime import date

import pytest

from tests.shortage_support import FIRST, SEASON, SECOND, THIRD, files
from tests.test_extra_tournament_candidates import EXTRA, _batch, _search, _season
from tournament_scheduler.application.canonical_season import played_lock
from tournament_scheduler.application.canonical_season.constraints import release_request_constraints
from tournament_scheduler.application.canonical_season.request_preview import preview_request
from tournament_scheduler.application.canonical_season.rink_closures import close_rink
from tournament_scheduler.cli.close_rink_command import render_close_rink
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.request_constraints import (
    RequestConstraintError,
    validate_and_normalize,
    request_constraint_violations,
)

WHY = "Compressor repair"


@pytest.fixture
def season(tmp_path):
    return _season(tmp_path)


def _close(service, arena, first, last=None, **options):
    return close_rink(service, season=SEASON, arena=arena, date_from=first, date_to=last, reason=WHY, **options)


def _hit(result):
    return [row["id"] for conflict in result["conflicts"] for row in conflict["tournaments"]]


def _constraints_ok(service, *operations):
    return _batch(service, *operations, dry_run=True)["verdict"]["checks"]["request_constraints_acceptable"]


def test_the_dry_run_lists_the_tournaments_and_writes_nothing(season):
    before = files(season)
    shown = _close(season, "arena a", "2026-09-10", "2026-09-30", dry_run=True)
    assert (_hit(shown), shown["recorded"], files(season) == before) == ([FIRST], False, True)
    recorded = _close(season, "Arena A", "2026-09-10", "2026-09-30")
    assert (_hit(recorded), recorded["recorded"]) == ([FIRST], True)
    assert _hit(_close(season, "Arena A", "2026-09-13", dry_run=True)) == []


def test_every_tournament_in_the_closed_rink_is_reported_by_itself(season):
    _close(season, "Arena A", "2026-09-10", "2026-09-30")
    snapshot = season.load(SEASON)
    plan = snapshot.schedule["plan"]
    next(item for item in plan["tournaments"] if item["id"] == SECOND)["arena"] = "Arena A"
    found = request_constraint_violations(plan, snapshot.decisions)
    assert {(item["code"], item["tournament_id"], item["arena"]) for item in found} == {
        ("rink_closed", FIRST, "Arena A"), ("rink_closed", SECOND, "Arena A")}


def test_no_change_can_put_a_tournament_in_the_closed_rink(season):
    _close(season, "Jar Isforum", "2026-11-07", "2026-11-08")
    assert _constraints_ok(season, EXTRA) is False
    assert _constraints_ok(season, {**EXTRA, "date": "2026-11-14"}) is True
    assert _constraints_ok(season, {"op": "move", "tournament_id": THIRD, "date": "2026-11-07"}) is True


def test_the_search_for_new_tournaments_skips_the_closed_days(season):
    assert [item["date"] for item in _search(season)["tournaments"]] == ["2026-11-07"]
    _close(season, "Jar Isforum", "2026-11-07", "2026-11-08")
    assert [item["date"] for item in _search(season)["tournaments"]] == ["2026-11-14"]


def test_the_rink_can_be_opened_again(season):
    closed = _close(season, "Jar Isforum", "2026-11-07")
    release_request_constraints(season, season=SEASON, constraint_ids=[closed["constraint_id"]], actor="t", note="Open")
    assert _constraints_ok(season, EXTRA) is True


@pytest.mark.parametrize(("arena", "first", "last", "message"), [
    ("Nowhere", "2026-09-10", None, "unknown arena"),
    ("Arena A", "2026-09-10", "2026-09-01", "is after"),
    ("Arena A", "10 september", None, "date_from"),
])
def test_an_unclear_closure_is_refused(season, arena, first, last, message):
    before = files(season)
    with pytest.raises((SeasonStateError, RequestConstraintError), match=message):
        _close(season, arena, first, last)
    assert files(season) == before


@pytest.mark.parametrize("change", [{"arena": None}, {"teams": [{"club": "Jar", "label": "Jar1"}]}, {"min_days": 3}])
def test_a_closure_names_a_rink_and_only_a_rink(season, change):
    closure = {"type": "rink_closed", "arena": "Arena A", "teams": [], "date_from": "2026-09-10", "min_days": None}
    with pytest.raises((SeasonStateError, RequestConstraintError)):
        preview_request(season, season=SEASON, **{**closure, **change})
    with pytest.raises(RequestConstraintError):
        validate_and_normalize(
            {"type": "team_unavailable", "teams": [{"club": "Jar", "label": "Jar1"}], "date_from": "2026-09-10",
             "arena": "Arena A"}, season.load(SEASON).schedule["plan"])


def test_a_rink_is_found_with_or_without_norwegian_letters(season):
    shown = _close(season, "Tønsberghallen", "2026-11-07", dry_run=True)
    assert shown["request"]["arena"] == "Tonsberghallen"


def test_the_command_says_what_to_do_next(season, capsys):
    command = ["season", "close-rink", "--season", SEASON, "--root", str(season.store.root), "--arena", "Arena A",
               "--date-from", "2026-09-12", "--reason", WHY]
    assert main([*command, "--dry-run"]) == 0
    shown = capsys.readouterr().out
    assert "Would record: Arena A is closed 2026-09-12" in shown and FIRST in shown and "Nothing is recorded" in shown
    assert main(command) == 0
    shown = capsys.readouterr().out
    assert "1 planned tournament(s) must be moved or cancelled" in shown and "release-constraint" in shown


def test_a_closure_that_has_begun_counts_from_today(season, monkeypatch):
    monkeypatch.setattr(played_lock, "current_day", lambda: date(2026, 9, 15))
    first_day = {t["id"]: t["date"] for t in season.load(SEASON).schedule["plan"]["tournaments"]}[FIRST]
    assert first_day < "2026-09-15"
    closed = _close(season, "Arena A", "2026-09-10", "2026-09-30")
    assert (closed["request"]["date_from"], _hit(closed), closed["recorded"]) == ("2026-09-15", [], True)
    snapshot = season.load(SEASON)
    assert request_constraint_violations(snapshot.schedule["plan"], snapshot.decisions) == []
    with pytest.raises(SeasonStateError, match="already past"):
        _close(season, "Arena A", "2026-09-10", "2026-09-14")


def test_the_same_closure_is_recorded_once_and_can_come_back_after_a_release(season):
    first = _close(season, "Arena A", "2026-09-10", "2026-09-30")
    before = files(season)
    again = close_rink(season, season=SEASON, arena="Arena A", date_from="2026-09-11", date_to="2026-09-20", reason="Other")
    assert (again["already_recorded"], again["recorded"], again["reason"]) == (True, False, WHY)
    assert again["constraint_id"] == first["constraint_id"]
    assert render_close_rink(again).startswith("Already recorded") and files(season) == before

    release_request_constraints(season, season=SEASON, constraint_ids=[first["constraint_id"]], actor="t", note="Open")
    back = _close(season, "Arena A", "2026-09-10", "2026-09-30")
    assert back["recorded"] is True
    snapshot = season.load(SEASON)
    assert [v["constraint_id"] for v in request_constraint_violations(snapshot.schedule["plan"], snapshot.decisions)] == [
        back["constraint_id"]]
