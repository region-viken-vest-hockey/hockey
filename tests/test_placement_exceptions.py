"""Scoped placement exceptions: one tournament, one exact slot, named rules, nothing else."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_operational_acceptability import _fixed_busy_season
from tests.test_refresh_calendar_evidence import _patch_refresh_inputs, _promote
from tests.test_season_maintenance import YEAR
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.consequence_preview import preview_canonical_operation
from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.application.canonical_season.placement_audit import placement_audit
from tournament_scheduler.application.canonical_season.store_facade import mark_export_fresh, refresh_calendars
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.season.placement_exceptions import PlacementExceptionError, normalize_request, parse_specification
from tournament_scheduler.season.scoped_acceptability import check_scoped_acceptability
from tournament_scheduler.season.state import PLACEMENT_EXCEPTIONS_KEY, canonical_state_revision

BUSY = "2026-10-17"
OTHER_BUSY = "2026-10-24"
FREE = "2026-10-31"
WHY = {"reason": "Nordby gave up its training", "source": "e-mail from Nordby 2026-10-01"}
WHY_FLAGS = ["--placement-exception-reason", WHY["reason"], "--placement-exception-source", WHY["source"]]


@pytest.fixture
def season(tmp_path: Path) -> CanonicalSeasonService:
    """T1 (Nordby) and T2 (Sorby) on free ice; both hosts are busy on two Saturdays."""

    root, _plan, _problem = _fixed_busy_season(tmp_path, busy_date=BUSY)
    service = CanonicalSeasonService(root=root)
    snapshot = service.load(YEAR)
    busy = snapshot.schedule["verification_context"]["problem"]["club_busy_intervals"]
    busy["Nordby"].append({"date": OTHER_BUSY, "start": "09:00", "end": "11:00"})
    busy["Sorby"] = [{"date": day, "start": "07:00", "end": "14:00"} for day in (BUSY, OTHER_BUSY)]
    service.store.write(snapshot)
    return service


def _files(service: CanonicalSeasonService) -> dict[str, bytes]:
    root = Path(service.store.root)
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _revision(service: CanonicalSeasonService) -> str:
    snapshot = service.load(YEAR)
    return canonical_state_revision(snapshot.schedule, snapshot.decisions)


def _move(
    service: CanonicalSeasonService, *exceptions: dict[str, Any], tournament_id: str = "T1",
    request_id: str | None = None, **target: Any,
):
    return service.move_tournament(
        season=YEAR, tournament_id=tournament_id, placement_exceptions=list(exceptions), actor="kari",
        request_id=request_id, **(target or {"date": BUSY}),
    )


def _release_move_protections(service: CanonicalSeasonService) -> None:
    ids = [record["id"] for record in service.load(YEAR).decisions["change_protections"]]
    service.release_change_protections(season=YEAR, protection_ids=ids, actor="kari", note="new request")


def _needed(service: CanonicalSeasonService, tournament_id: str = "T1", **target: Any) -> str:
    preview = summarize_move_dry_run(service, season=YEAR, tournament_id=tournament_id, **(target or {"date": BUSY}))
    [needed] = preview["required_placement_exceptions"]
    return needed["exception"]


def _exception(text: str, **changes: str) -> dict[str, Any]:
    return {**parse_specification(text, **WHY), **changes}


def _records(service: CanonicalSeasonService) -> list[dict[str, Any]]:
    return service.load(YEAR).decisions.get(PLACEMENT_EXCEPTIONS_KEY) or []


def _status(service: CanonicalSeasonService, tournament_id: str = "T1") -> str:
    rows = placement_audit(service, season=YEAR)["tournaments"]
    return next(row["status"] for row in rows if row["tournament_id"] == tournament_id)


# --- acceptance and its scope ---------------------------------------------------------


def test_no_go_move_is_refused_with_the_exact_exception_it_would_need(season) -> None:
    before = _files(season)
    needed = _needed(season)
    with pytest.raises(SeasonStateError, match="operational placement work") as refused:
        _move(season)
    assert f"--placement-exception '{needed}'" in str(refused.value)
    assert _files(season) == before


def test_exact_exception_is_accepted_and_recorded_with_its_provenance(season) -> None:
    revision = _revision(season)
    exception = _exception(_needed(season))
    _move(season, exception, request_id="REQ-1")

    [record] = _records(season)
    assert record["tournament_id"] == "T1"
    assert record["placement"] == {
        "date": BUSY, "start_time": "10:00", "end_time": "12:00", "minutes": 120,
        "host_club": "Nordby", "arena": "Nordby Arena",
    }
    assert record["rules"] == ["fixed_busy_placement"]
    assert (record["actor"], record["reason"], record["source"]) == ("kari", WHY["reason"], WHY["source"])
    assert (record["reviewed_revision"], record["request_id"]) == (revision, "REQ-1")
    decisions = season.load(YEAR).decisions
    assert decisions["history"][-1]["details"]["placement_exceptions"] == [record]
    # An exception is not a booking.
    assert not decisions.get("manual_booking_assertions") and not decisions.get("calendar_booking_associations")
    assert _status(season) == "AUTHORIZED_EXCEPTION"
    assert _status(season, "T2") == "PASS"


@pytest.mark.parametrize(
    "changes",
    [
        {"rules": ["host_confirmation_dependency"]},
        {"rules": ["fixed_busy_placement", "manual_calendar_placement"]},
        {"tournament_id": "T2"},
        {"date": OTHER_BUSY},
        {"start_time": "11:00"},
        {"minutes": 60},
        {"host_club": "Sorby"},
        {"arena": "Sorby Arena"},
        {"reviewed_revision": "0" * 64},
    ],
    ids=lambda changes: next(iter(changes)) + "=" + str(next(iter(changes.values())))[:28],
)
def test_an_exception_for_anything_else_does_not_cover_the_move(season, changes) -> None:
    exception = _exception(_needed(season), **changes)
    before = _files(season)
    preview = summarize_move_dry_run(season, season=YEAR, tournament_id="T1", date=BUSY, placement_exceptions=[exception])
    assert preview["verdict"]["applicable"] is False
    with pytest.raises(SeasonStateError):
        _move(season, exception)
    assert _files(season) == before


def test_an_exception_that_nothing_needs_is_refused_instead_of_stored(season) -> None:
    exception = _exception(_needed(season))
    before = _files(season)
    with pytest.raises(SeasonStateError, match="another placement|no new no-go placement"):
        _move(season, exception, date=FREE)
    assert _files(season) == before


@pytest.mark.parametrize("missing", ["reason", "source", "start_time", "rules", "reviewed_revision"])
def test_every_scoping_fact_is_mandatory(season, missing) -> None:
    raw = _exception(_needed(season))
    raw[missing] = [] if missing == "rules" else ""
    with pytest.raises(PlacementExceptionError):
        normalize_request(raw)
    with pytest.raises(SeasonStateError):
        _move(season, raw)


# --- no inheritance ---------------------------------------------------------------------


def test_exception_does_not_follow_the_tournament_to_another_no_go_slot(season) -> None:
    _move(season, _exception(_needed(season)))
    _release_move_protections(season)
    before = _files(season)
    # The tournament already had a conflict; that must not make the next one look old.
    for target in ({"date": OTHER_BUSY}, {"start_time": "11:00"}, {"arena": "Sorby Arena"},
                   {"arena": "Sorby Arena", "host_club": "Sorby"}):
        with pytest.raises(SeasonStateError, match="operational placement work"):
            _move(season, **target)
    with pytest.raises(SeasonStateError, match="operational placement work"):
        _move(season, tournament_id="T2", date=OTHER_BUSY)
    assert _files(season) == before


def test_moving_away_leaves_a_stale_exception_and_only_the_same_slot_matches_again(season) -> None:
    _move(season, _exception(_needed(season)))
    _release_move_protections(season)
    _move(season, date=FREE)
    report = placement_audit(season, season=YEAR)
    [row] = report["exceptions"]
    assert (row["state"], row["reasons"]) == ("stale", ["placement_changed"])
    assert report["stale_exception_ids"] == [row["id"]]
    assert _status(season) == "PASS"

    # Read-only discovery reports the slot as blocked even though the record matches it.
    _release_move_protections(season)
    found = summarize_move_dry_run(season, season=YEAR, tournament_id="T1", date=BUSY, collect_preconditions=True)
    assert found["verdict"]["applicable"] is False
    _move(season)
    assert _status(season) == "AUTHORIZED_EXCEPTION"
    assert len(_records(season)) == 1


def test_changed_duration_makes_the_exception_inapplicable(season) -> None:
    _move(season, _exception(_needed(season)))
    season.set_ice_time_minutes(season=YEAR, tournament_id="T1", minutes=180, request_id="longer", actor="kari", note="host said so")
    report = placement_audit(season, season=YEAR)
    assert report["exceptions"][0]["reasons"] == ["placement_changed"]
    assert next(row["status"] for row in report["tournaments"] if row["tournament_id"] == "T1") == "BLOCKED"


def test_batch_needs_an_exception_for_each_tournament_and_cannot_transfer_one(season) -> None:
    operations = [{"op": "move", "tournament_id": "T1", "date": BUSY}, {"op": "move", "tournament_id": "T2", "date": OTHER_BUSY}]
    batch = dict(season=YEAR, operations=operations, scope=["T1", "T2"], request_id="both", actor="kari")
    needed = batch_maintenance(season, dry_run=True, **batch)["operational_acceptability"]["required_placement_exceptions"]
    first, second = (_exception(item["exception"]) for item in needed)
    assert (first["tournament_id"], second["tournament_id"]) == ("T1", "T2")

    before = _files(season)
    with pytest.raises(SeasonStateError, match="places T2 inside"):
        batch_maintenance(season, placement_exceptions=[first], **batch)
    with pytest.raises(SeasonStateError, match="places T2 inside"):
        batch_maintenance(season, placement_exceptions=[first, {**first, "tournament_id": "T2"}], **batch)
    assert _files(season) == before

    preview = batch_maintenance(season, dry_run=True, placement_exceptions=[first, second], **batch)
    assert preview["refused"] is False
    bound = dict(expected_revision=preview["before_canonical_revision"], expected_token=preview["reviewed_token"])
    with pytest.raises(SeasonStateError, match="no longer matches the preview"):
        batch_maintenance(season, placement_exceptions=[{**first, "reason": "other"}, second], **batch, **bound)
    assert _files(season) == before
    applied = batch_maintenance(season, placement_exceptions=[first, second], **batch, **bound)
    assert applied["candidate_schedule_revision"] == preview["candidate_schedule_revision"]
    assert [record["tournament_id"] for record in _records(season)] == ["T1", "T2"]


# --- bypass attempts --------------------------------------------------------------------


def test_generic_flags_authorize_nothing_through_any_cli_command(season, tmp_path, capsys) -> None:
    operations = tmp_path / "operations.json"
    operations.write_text(json.dumps([{"op": "move", "tournament_id": "T1", "date": BUSY}]), encoding="utf-8")
    common = ["--season", YEAR, "--root", str(season.store.root)]
    generic = ["--allow-manual-placement", "--allow-host-confirmation"]
    move = ["--tournament-id", "T1", "--date", BUSY]
    batch = ["--operations", str(operations), "--scope", "T1", "--request-id", "r"]
    before = _files(season)

    assert main(["season", "move", *common, *move, *generic]) == 1
    refused = capsys.readouterr()
    assert "authorize nothing on a canonical season" in refused.err
    assert _needed(season) in refused.out  # one unwrapped line that can be copied back

    assert main(["season", "move", *common, *move, *generic, "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"]["applicable"] is False
    assert main(["season", "preview", *common, "--operation", "move", *move, *generic, "--fail-on-blocked"]) == 3
    assert main(["season", "batch", *common, *batch, *generic, "--dry-run", "--json"]) == 0
    capsys.readouterr()
    preview = batch_maintenance(
        season, season=YEAR, operations=json.loads(operations.read_text()), scope=["T1"], request_id="r", dry_run=True
    )
    bound = ["--expected-revision", preview["before_canonical_revision"], "--reviewed-token", preview["reviewed_token"]]
    assert main(["season", "batch", *common, *batch, *generic, *bound]) == 1
    assert _files(season) == before


def test_cli_preview_output_can_be_passed_back_to_apply(season, capsys) -> None:
    move = ["season", "move", "--season", YEAR, "--root", str(season.store.root), "--tournament-id", "T1", "--date", BUSY]
    assert main([*move, "--dry-run"]) == 0
    line = next(line for line in capsys.readouterr().out.splitlines() if "--placement-exception 'tournament=" in line)
    scope = line.split("'")[1]
    assert main([*move, "--placement-exception", scope]) == 1  # no reason or source
    assert main([*move, "--placement-exception", scope, *WHY_FLAGS]) == 0
    assert [record["tournament_id"] for record in _records(season)] == ["T1"]


def test_preview_and_apply_agree(season) -> None:
    exception = _exception(_needed(season))
    arguments = dict(season=YEAR, tournament_id="T1", date=BUSY)
    before = _files(season)
    blocked = preview_canonical_operation(season, operation="move", **arguments)
    allowed = preview_canonical_operation(season, operation="move", placement_exceptions=[exception], **arguments)
    assert (blocked["verdict"]["applicable"], allowed["verdict"]["applicable"]) == (False, True)
    assert _files(season) == before
    applied = season.move_tournament(placement_exceptions=[exception], **arguments)
    assert applied["revision"] == allowed["candidate_fingerprint"]


def test_recorded_exceptions_are_not_applied_unless_the_operation_reads_them() -> None:
    """Repair and search call the rule without the ledger; a matching record then grants nothing."""

    slot = {"id": "T1", "start_time": "10:00", "host_club": "Nordby", "arena": "Hall", "age_group": "U10"}
    problem = {
        "ice_time_minutes": {"U10": 120},
        "club_busy_intervals": {"Nordby": [{"date": BUSY, "start": "09:00", "end": "11:00"}]},
    }
    states = ({"tournaments": [{**slot, "date": FREE}]}, {}, {"tournaments": [{**slot, "date": BUSY}]},
              {"manual_external_conflict_placements": [{"tournament_id": "T1"}]})
    first = check_scoped_acceptability(*states, problem=problem, revision="r1")
    supplied = _exception(first["required_placement_exceptions"][0]["exception"])
    accepted = check_scoped_acceptability(*states, problem=problem, revision="r1", supplied=[supplied])
    ledger = {PLACEMENT_EXCEPTIONS_KEY: accepted["placement_exceptions"]}
    assert check_scoped_acceptability(*states, problem=problem, revision="r2", decisions=ledger)["ok"] is True
    assert check_scoped_acceptability(*states, problem=problem, revision="r2")["ok"] is False


def test_unplaced_work_cannot_be_authorized_as_a_placement() -> None:
    after = {"tournaments": [], "unresolved_tournament_placements": [{"id": "unplaced_placement:U9:2027-02-21"}]}
    result = check_scoped_acceptability({"tournaments": []}, {}, after, {}, problem={}, revision="r")
    assert result["ok"] is False
    assert "required_placement_exceptions" not in result
    assert "no exact interval" in result["regressions"][-1]["message"]


# --- preservation and audit ---------------------------------------------------------------


def test_exceptions_survive_export_and_reload_and_are_part_of_the_revision(season) -> None:
    before = _revision(season)
    _move(season, _exception(_needed(season)))
    records = _records(season)
    snapshot = season.load(YEAR)
    without = {key: value for key, value in snapshot.decisions.items() if key not in (PLACEMENT_EXCEPTIONS_KEY, "canonical_state_revision")}
    from tournament_scheduler.season.state import compute_canonical_state_revision

    assert _revision(season) not in (before, compute_canonical_state_revision(snapshot.schedule, without))
    mark_export_fresh(season=YEAR, root=season.store.root, expected_revision=_revision(season), actor="kari")
    CanonicalSeasonStore(season.store.root).write(season.load(YEAR))
    reloaded = CanonicalSeasonService(root=season.store.root)
    assert _records(reloaded) == records
    assert _status(reloaded) == "AUTHORIZED_EXCEPTION"


def test_refresh_keeps_the_exception_and_reports_a_conflict_nobody_accepted(tmp_path, monkeypatch) -> None:
    def event(start: str, hours: float) -> dict[str, Any]:
        return {"date": "19.09.2026", "name": "Training", "datetime": f"2026-09-19T{start}:00", "duration_hours": hours}

    def refresh(*events: dict[str, Any]) -> None:
        _patch_refresh_inputs(monkeypatch, busy=True, events_override=list(events))
        refresh_calendars(season=YEAR, root=root, input_path="input.xlsx", actor="tester")

    root = _promote(tmp_path)
    service = CanonicalSeasonService(root=root)
    tournament_id = service.load(YEAR).schedule["plan"]["tournaments"][0]["id"]
    known = event("09:00", 2.0)
    refresh(known)
    _move(service, _exception(_needed(service, tournament_id, date="2026-09-19")), tournament_id=tournament_id, date="2026-09-19")
    records = _records(service)

    refresh(known, event("20:00", 1.0))
    assert _records(service) == records
    assert _status(service, tournament_id) == "AUTHORIZED_EXCEPTION"

    refresh(known, event("11:30", 1.0))
    report = placement_audit(service, season=YEAR)
    assert _records(service) == records
    assert report["exceptions"][0]["reasons"] == ["calendar_conflict_changed"]
    assert report["counts"]["REVIEW_REQUIRED"] == 1


def _place_on_busy_ice_without_a_decision(service: CanonicalSeasonService, events: list[dict[str, str]]) -> None:
    snapshot = service.load(YEAR)
    problem = snapshot.schedule["verification_context"]["problem"]
    problem["club_busy_intervals"]["Nordby"] = [{"date": "2026-10-10", **event} for event in events]
    service.store.write(snapshot)


def test_audit_blocks_an_unbooked_no_go_placement_but_never_a_booked_one(season) -> None:
    _place_on_busy_ice_without_a_decision(season, [{"start": "11:00", "end": "13:00", "calendar_event": "Elite"}])
    assert _status(season) == "BLOCKED"
    season.set_manual_booking_assertion(season=YEAR, tournament_id="T1", booking_status="booked", actor="kari", note="club")
    before = _files(season)
    assert _status(season) == "REVIEW_REQUIRED"
    assert _files(season) == before


def test_audit_does_not_flag_a_booked_tournament_for_its_own_calendar_events(season) -> None:
    own = [
        {"start": "10:00", "end": "12:00", "calendar_event": "Serierunde"},
        {"start": "10:00", "end": "12:00", "calendar_event": "Sorby"},
        {"start": "10:00", "end": "11:30", "calendar_event": "TURNERING U10"},
    ]
    _place_on_busy_ice_without_a_decision(season, own)
    assert _status(season) == "BLOCKED"
    season.set_manual_booking_assertion(season=YEAR, tournament_id="T1", booking_status="booked", actor="kari", note="club")
    assert _status(season) == "PASS"
    _place_on_busy_ice_without_a_decision(season, [*own, {"start": "10:30", "end": "11:00", "calendar_event": "U100 cup"}])
    assert _status(season) == "REVIEW_REQUIRED"


def test_audit_command_is_read_only(season, capsys) -> None:
    _move(season, _exception(_needed(season)))
    _release_move_protections(season)
    _move(season, date=FREE)
    before = _files(season)
    command = ["season", "audit-placements", "--season", YEAR, "--root", str(season.store.root)]
    assert main(command) == 0
    assert "no longer apply" in capsys.readouterr().out.lower()
    assert main([*command, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["counts"] == {"PASS": 2, "AUTHORIZED_EXCEPTION": 0, "REVIEW_REQUIRED": 0, "BLOCKED": 0}
    assert (report["writes_canonical_state"], report["affects_publication"]) == (False, False)
    assert _files(season) == before


# --- days that a trusted calendar was not read for --------------------------------------


def _read_calendars_until(service: CanonicalSeasonService, last_day: str) -> None:
    snapshot = service.load(YEAR)
    for detail in snapshot.schedule["verification_context"]["problem"]["club_source_integrity_details"].values():
        detail["observed_end"] = last_day
    service.store.write(snapshot)


def test_a_move_past_the_end_of_the_calendar_needs_the_exact_exception(season) -> None:
    _read_calendars_until(season, "2026-10-30")
    before = _files(season)
    needed = _needed(season, date=FREE)
    assert "rules=manual_calendar_placement" in needed
    preview = preview_canonical_operation(season, operation="move", season=YEAR, tournament_id="T1", date=FREE)
    assert preview["verdict"]["applicable"] is False
    with pytest.raises(SeasonStateError, match="no trustworthy calendar evidence for that day"):
        _move(season, date=FREE)
    assert _files(season) == before

    _move(season, _exception(needed), date=FREE)
    [record] = _records(season)
    assert record["rules"] == ["manual_calendar_placement"]


def test_a_batch_move_past_the_end_of_the_calendar_needs_the_exact_exception(season) -> None:
    _read_calendars_until(season, "2026-10-30")
    batch = {
        "season": YEAR, "operations": [{"op": "move", "tournament_id": "T1", "date": FREE}], "scope": ["T1"],
        "request_id": "REQ-1", "actor": "kari",
    }
    blocked = batch_maintenance(season, **batch, dry_run=True)
    assert blocked["verdict"]["applicable"] is False
    with pytest.raises(SeasonStateError, match="placement-exception"):
        batch_maintenance(season, **batch)
    [needed] = blocked["operational_acceptability"]["required_placement_exceptions"]
    accepted = _exception(needed["exception"])
    assert batch_maintenance(season, **batch, placement_exceptions=[accepted])["committed"] is True


def test_a_tournament_that_stays_on_such_a_day_is_reported_and_blocks_no_other_move(season) -> None:
    snapshot = season.load(YEAR)
    [_t1, t2] = snapshot.schedule["plan"]["tournaments"]
    problem = snapshot.schedule["verification_context"]["problem"]
    problem["club_source_integrity_details"]["Sorby"]["observed_end"] = "2026-10-01"
    season.store.write(snapshot)

    reported = verify_canonical_candidate(snapshot.schedule["plan"], problem)["manual_calendar_placements"]
    assert [item["tournament_id"] for item in reported] == ["T2"]
    _move(season, date=FREE)
    after = {item["id"]: item for item in season.load(YEAR).schedule["plan"]["tournaments"]}
    assert after["T1"]["date"] == FREE and after["T2"] == t2
