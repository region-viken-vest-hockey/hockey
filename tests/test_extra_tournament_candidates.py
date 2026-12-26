"""Extra tournaments: the solver search, the canonical ``add_tournament`` change and its history."""

from __future__ import annotations

import json
from datetime import date

import pytest

from tests.shortage_support import FIRST, SEASON, files, make_season
from tournament_scheduler.application.canonical_season import extra_tournament_search
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.extra_tournament_search import search_extra_tournaments
from tournament_scheduler.application.canonical_season.slot_windows import minutes
from tournament_scheduler.application.canonical_season.store_facade import add_banned_date
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.participation.targets import LATE_ENTRY_KEY
from tournament_scheduler.participation.withdrawals import append_withdrawal_records, build_withdrawal_records
from tournament_scheduler.placement.extra_tournaments import FreeIce, build_extra_tournament_problem
from tournament_scheduler.publication.baseline import projection_problem_from_schedule
from tournament_scheduler.publication.mutation_history import PublishedMutationHistoryError, replay_recorded_mutations
from tournament_scheduler.publication.projection_guard import tournament_projection
from tournament_scheduler.season.placement_exceptions import parse_specification

WAITING = ("Jar", "Jutul", "Holmen", "Skien")
AFTER = "2026-11-06"
EXTRA = {
    "op": "add_tournament", "tournament_id": "rvv-0001", "age_group": "U10", "host_club": "Jar", "arena": "Jar Isforum",
    "date": "2026-11-07", "start_time": "10:00", "teams": ["Jar1", "Jutul1", "Holmen1", "Skien1"],
}


def _season(tmp_path, *waiting, trusted=("Jar",), busy=()):
    """Four teams have no tournament, and all places are taken. Jar has a calendar that can be trusted."""
    service = make_season(tmp_path, *(waiting or WAITING))
    snapshot = service.load(SEASON)
    problem = snapshot.schedule["verification_context"]["problem"]
    problem["ice_time_minutes"] = {"U10": 120}
    problem["end_date"] = "2026-11-15"
    for club in trusted:
        problem["club_calendar_status"][club] = "known"
        problem["club_source_integrity"][club] = "complete"
        problem["club_coverage_proven"][club] = True
        problem["club_source_integrity_details"][club] = {
            "observed_start": "2026-09-01", "observed_end": "2026-12-31", "requested_start": "2026-09-01",
            "requested_end": "2026-12-31", "event_count": 1}
        problem["club_busy_intervals"][club] = [
            {"date": day, "start": start, "end": end, "availability": kind} for day, start, end, kind in busy]
    CanonicalSeasonStore(service.store.root).write(snapshot)
    return service


@pytest.fixture
def season(tmp_path):
    return _season(tmp_path)


def _search(service, **options):
    pytest.importorskip("ortools")
    return search_extra_tournaments(service, season=SEASON, **{"after": AFTER, **options})


def _batch(service, *operations, scope=None, **options):
    return batch_maintenance(
        service, season=SEASON, operations=list(operations), request_id="extra", actor="tester",
        scope=scope or sorted({op["tournament_id"] for op in operations}), **options)


def _apply(service, *operations):
    preview = _batch(service, *operations, dry_run=True)
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    return _batch(service, *operations, expected_revision=preview["before_canonical_revision"],
                  expected_token=preview["reviewed_token"])


# --- search --------------------------------------------------------------------------------


def test_the_search_places_a_tournament_for_the_teams_without_one(season):
    before = files(season)
    result = _search(season)

    assert files(season) == before
    [found] = result["tournaments"]
    assert found["host_club"] == "Jar" and found["arena"] == "Jar Isforum"
    assert found["teams"][0] == "Jar1" and set(found["teams"]) == {"Jar1", "Jutul1", "Holmen1", "Skien1"}
    assert found["start_time"] == "09:00" and found["end_time"] == "11:00"
    assert (result["missing_before"], result["missing_after"], result["proven_least_missing_in_reach"]) == (4, 0, 0)
    assert result["status"] == "optimal" and result["places_over_target"] == 0
    assert result["review"]["applicable"] is True
    assert _search(season) == result


def test_the_proposal_can_be_applied_as_it_is(season):
    scenario = _search(season)["scenario"]
    assert _apply(season, *scenario["operations"])["committed"] is True
    again = _search(season)
    assert again["missing_before"] == 0 and again["tournaments"] == [] and again["scenario"] is None


def test_ice_that_is_not_known_to_be_free_is_not_used(tmp_path):
    """Movable ice is busy too, and a banned day has no ice."""
    service = _season(tmp_path, busy=[
        ("2026-11-07", "09:00", "19:00", "fixed_busy"), ("2026-11-08", "00:00", "13:10", "movable_busy"),
        ("2026-11-08", "20:00", "24:00", "fixed_busy")])
    add_banned_date(season=SEASON, date="2026-11-14", root=service.store.root, request_id="r", actor="t", note="n")
    result = _search(service)
    assert [(item["date"], item["start_time"]) for item in result["tournaments"]] in (
        [("2026-11-08", "13:10")], [("2026-11-15", "09:00")])
    assert _search(service, max_new=1, hosts=["Jar"], window_end="11:00", after="2026-11-15")["tournaments"] == []


def test_a_host_without_evidence_is_left_out_unless_asked_for(tmp_path):
    service = _season(tmp_path, trusted=())
    snapshot = service.load(SEASON)
    snapshot.schedule["verification_context"]["problem"]["club_calendar_status"]["Jar"] = "untrusted"
    CanonicalSeasonStore(service.store.root).write(snapshot)
    result = _search(service)
    assert result["tournaments"] == [] and "Jar" in result["hosts_without_evidence"]
    assert {row["reason"] for row in result["shortages"]} == {"no_free_ice_left_in_period"}

    asked = _search(service, include_unconfirmed_hosts=True, hosts=["Jar"])
    [found] = asked["tournaments"]
    assert found["needs_host_confirmation"] is True
    assert asked["review"]["applicable"] is False and asked["review"]["blockers"] == []
    [needed] = asked["review"]["host_confirmations"]
    assert needed["tournament_id"] == found["tournament_id"] and "rules=" in needed["placement_exception"]


def test_a_day_that_the_trusted_calendar_does_not_cover_needs_the_host_in_the_batch_too(season):
    snapshot = season.load(SEASON)
    details = snapshot.schedule["verification_context"]["problem"]["club_source_integrity_details"]["Jar"]
    details["observed_end"] = details["requested_end"] = "2026-10-31"
    CanonicalSeasonStore(season.store.root).write(snapshot)
    assert _search(season, hosts=["Jar"])["tournaments"] == []

    result = _search(season, hosts=["Jar"], include_unconfirmed_hosts=True)
    assert result["review"]["applicable"] is False and result["review"]["blockers"] == []
    [needed] = result["review"]["host_confirmations"]

    operations = result["scenario"]["operations"]
    preview = _batch(season, *operations, dry_run=True)
    assert preview["verdict"]["applicable"] is False
    assert preview["verdict"]["checks"]["operational_acceptable"] is False
    with pytest.raises(SeasonStateError, match="placement-exception"):
        _batch(season, *operations)

    said_yes = parse_specification(needed["placement_exception"], reason="Jar said yes", source="mail from Jar")
    assert _batch(season, *operations, dry_run=True, placement_exceptions=[said_yes])["verdict"]["applicable"] is True
    assert _batch(season, *operations, placement_exceptions=[said_yes])["committed"] is True


def test_a_team_that_is_away_is_not_used(tmp_path):
    service = _season(tmp_path, *WAITING, "Tønsberg")
    snapshot = service.load(SEASON)
    problem = snapshot.schedule["verification_context"]["problem"]
    built = build_extra_tournament_problem(
        snapshot.schedule["plan"], problem, shortages={("Jar", "U10", "before_christmas"): 1},
        free_ice={("Jar", date(2026, 11, 7)): FreeIce("Jar Isforum", ((540, 700),))}, gap_days=14, start_step=30,
        constraints=[
            {"type": "team_unavailable", "date_from": "2026-11-07", "teams": [{"club": "Skien", "label": "Skien1", "age_group": "U10"}]},
            {"type": "minimum_gap", "min_days": 21, "teams": [{"club": "C", "label": "C1", "age_group": "U10"}]}])
    [site] = built.sites
    names = {team[1] for team in site.teams}
    assert "Skien1" not in names and "C1" not in names
    assert {"Jar1", "C2"} <= names  # C2 played 20 days earlier, which is enough rest
    assert site.starts == (540, 570)


def test_a_choice_that_the_dry_run_refuses_is_ruled_out(season, monkeypatch):
    real, seen = extra_tournament_search.batch_maintenance, []

    def refuse_first(*args, **kwargs):
        report = real(*args, **kwargs)
        seen.append(kwargs["operations"][0]["date"])
        if len(seen) == 1:
            report["verdict"]["checks"]["schedule_acceptable"] = False
            report["verdict"]["blockers"] = [f"{kwargs['operations'][0]['tournament_id']} breaks a rule"]
        return report

    monkeypatch.setattr(extra_tournament_search, "batch_maintenance", refuse_first)
    result = _search(season)
    assert result["rounds"] == 2 and seen[0] != seen[1]
    assert result["review"]["applicable"] is True


@pytest.mark.parametrize(("options", "message"), [
    ({"hosts": ["Nope"]}, "Unknown host club"), ({"age_group": "U99"}, "Unknown age group"), ({"max_new": 0}, "limits"),
])
def test_a_wrong_argument_is_refused(season, options, message):
    with pytest.raises((SeasonStateError, ValueError), match=message):
        _search(season, **options)


def test_the_command_writes_a_scenario_that_the_preview_accepts(season, tmp_path, capsys):
    pytest.importorskip("ortools")
    root, path = str(season.store.root), tmp_path / "scenario.json"
    command = ["season", "extra-tournament-candidates", "--season", SEASON, "--root", root, "--after", AFTER]
    assert main([*command, "--output", str(path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert json.loads(path.read_text(encoding="utf-8")) == result["scenario"]
    assert main(command) == 0
    assert "U10 at Jar" in capsys.readouterr().out
    assert main([*command, "--host", "Nope"]) == 2


# --- the canonical change ------------------------------------------------------------------


def test_an_added_tournament_is_complete_protected_and_replayed(season):
    baseline = _projection(season)
    result = _apply(season, {**EXTRA, "start_time": "9:30"})
    assert result["changed_tournament_ids"] == ["rvv-0001"]

    after = season.load(SEASON)
    added = after.schedule["plan"]["tournaments"][-1]
    assert (added["start_time"], added["date"]) == ("09:30", "2026-11-07")
    assert len({frozenset((game["home"], game["away"])) for game in added["games"]}) == 6
    assert after.decisions["decisions"]["rvv-0001"]["status"] != "approved"

    history = after.decisions["history"]
    assert replay_recorded_mutations(baseline, history)[0] == replay_recorded_mutations(_projection(season), [])[0]
    # A baseline that was published after the addition already holds it.
    assert replay_recorded_mutations(_projection(season), history)[0].keys() == _projection(season).keys()

    moved = _batch(season, {"op": "move", "tournament_id": "rvv-0001", "start_time": "12:00"}, dry_run=True)
    assert moved["verdict"]["checks"]["change_protection_acceptable"] is False


def _projection(service):
    schedule = service.load(SEASON).schedule
    return tournament_projection(schedule["plan"], projection_problem_from_schedule(schedule))


def test_history_without_the_tournament_is_an_error():
    with pytest.raises(PublishedMutationHistoryError, match="new-tournament"):
        replay_recorded_mutations({}, [{"event": "batch_maintenance", "details": {"new_tournaments": [{}]}}])


@pytest.mark.parametrize(("change", "message"), [
    ({"tournament_id": FIRST}, "already used"),
    ({"tournament_id": "a b"}, "not a valid tournament id"),
    ({"teams": ["Jar1", "Nope"]}, "not a registered"),
    ({"teams": ["Jar1", "Jar1"]}, "same team twice"),
    ({"teams": []}, "teams"),
    ({"host_club": "Nope"}, "unknown host club"),
    ({"arena": "Holmen ishall"}, "belongs to Holmen"),
    ({"arena": "Jarr ishall"}, "unknown arena"),
    ({"age_group": "U99"}, "unknown age group"),
    ({"date": "2027-12-04"}, "outside the season"),
    ({"date": "7 november"}, "Invalid date"),
    ({"start_time": "25:00"}, "Invalid start_time"),
    ({"cancelled": True}, "unknown fields: cancelled"),
])
def test_a_tournament_without_one_clear_meaning_is_refused(season, change, message):
    before = files(season)
    with pytest.raises(SeasonStateError, match=message):
        _batch(season, {**EXTRA, **change}, dry_run=True)
    assert files(season) == before


def test_a_new_tournament_is_described_in_one_operation(season):
    with pytest.raises(SeasonStateError, match="added in this batch"):
        _batch(season, EXTRA, {"op": "cancel", "tournament_id": "rvv-0001"}, dry_run=True)
    with pytest.raises(SeasonStateError, match="already used"):
        _batch(season, EXTRA, EXTRA, dry_run=True)
    with pytest.raises(SeasonStateError, match="unknown tournament ids"):
        _batch(season, EXTRA, scope=["rvv-0001", "rvv-0002"], dry_run=True)


def test_a_new_tournament_must_pass_the_ordinary_rules(season):
    """Too few teams, and a team that plays elsewhere the same day."""
    small = _batch(season, {**EXTRA, "teams": ["Jar1", "Jutul1"]}, dry_run=True)
    assert small["verdict"]["applicable"] is False
    _apply(season, EXTRA)
    double = _batch(season, {**EXTRA, "tournament_id": "rvv-0002", "start_time": "15:00"}, dry_run=True)
    assert double["verdict"]["checks"]["schedule_acceptable"] is False


def test_a_team_cannot_play_before_it_enters(tmp_path):
    late = {"club": "Skien", "label": "Skien1", "age_group": "U10", LATE_ENTRY_KEY: "2026-11-08"}
    service = _season(tmp_path, "Jar", "Jutul", "Holmen", late)
    with pytest.raises(SeasonStateError, match="enters the season on 2026-11-08"):
        _batch(service, EXTRA, dry_run=True)


def test_a_team_that_has_withdrawn_gets_no_new_tournament(tmp_path):
    service = _season(tmp_path, *WAITING, "Tønsberg")
    snapshot = service.load(SEASON)
    append_withdrawal_records(snapshot.decisions, build_withdrawal_records(
        team={"club": "Skien", "label": "Skien1", "age_group": "U10"}, tournament_ids=[], request_id="r", actor="t",
        note="n", created_at="2026-10-01T00:00:00Z", source_revision="x", effective_from="2026-10-01"))
    CanonicalSeasonStore(service.store.root).write(snapshot)

    preview = _batch(service, EXTRA, dry_run=True)
    assert preview["verdict"]["applicable"] is False
    assert "withdrawn_team_participating" in {v["code"] for v in preview["verification_result"]["violations"]}

    [found] = _search(service)["tournaments"]
    assert "Skien1" not in found["teams"] and "Tønsberg1" in found["teams"]


def test_a_calendar_event_can_end_at_midnight():
    assert minutes("24:00") == 24 * 60
