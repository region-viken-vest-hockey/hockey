"""Rules-first slot discovery: owner delegation, one snapshot, one verdict, read-only."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from tests.test_consequence_preview import CLUBS, SEASON
from tests.test_move_candidates import _full_roster_tournaments, _tree_bytes
from tests.test_swap_candidates import _write
from tournament_scheduler.application.canonical_season import slot_search
from tournament_scheduler.application.canonical_season.consequence_preview import preview_canonical_operation
from tournament_scheduler.application.canonical_season.move_construction import MoveConstructionRefused
from tournament_scheduler.application.canonical_season.move_gates import MoveDiagnostics
from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.application.canonical_season.placements import move_tournament
from tournament_scheduler.application.canonical_season.slot_search import search_slot_candidates
from tournament_scheduler.application.canonical_season.slot_snapshot import PinnedSeasonService
from tournament_scheduler.application.canonical_season.slot_verdict import slot_verdict
from tournament_scheduler.application.canonical_season.slot_windows import calendar_windows
from tournament_scheduler.application.canonical_season.store_facade import add_banned_date, add_request_constraint
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_date_support import date_support, host_calendar_source
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot, CanonicalSeasonStore, SeasonStateError,
)
from tournament_scheduler.season.state import schedule_fingerprint

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
LOCK = {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None}


def _edit(root: Path, schedule_update=None, problem_update=None) -> None:
    store = CanonicalSeasonStore(root)
    snapshot = store.load(SEASON)
    if problem_update:
        problem_update(snapshot.schedule["verification_context"]["problem"])
    if schedule_update:
        schedule_update(snapshot.schedule)
        fingerprint = schedule_fingerprint(snapshot.schedule["plan"])
        snapshot.schedule["revision"] = snapshot.schedule["fingerprint"] = fingerprint
        snapshot.decisions["schedule_fingerprint"] = fingerprint
    store.write(CanonicalSeasonSnapshot(season=SEASON, schedule=snapshot.schedule, decisions=snapshot.decisions))


def _cover(problem: dict, clubs=CLUBS, start="2026-10-01", end="2026-10-31") -> None:
    for club in clubs:
        problem.setdefault("club_source_integrity", {})[club] = "complete"
        problem.setdefault("club_coverage_proven", {})[club] = True
        problem.setdefault("club_source_integrity_details", {})[club] = {
            "observed_start": start, "observed_end": end, "requested_start": start, "requested_end": end, "event_count": 0,
        }


def _seed(tmp_path: Path, overrides=None, tournaments=None) -> Path:
    root = tmp_path / "season"
    _write(root, tournaments or _full_roster_tournaments(), overrides)
    _edit(root, problem_update=_cover)
    return root


def _search(root: Path, **kwargs):
    kwargs.setdefault("tournament_id", "u10-a")
    kwargs.setdefault("now", NOW)
    return search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, **kwargs)


def _codes(candidate) -> set[str]:
    return {reason["code"] for reason in candidate["reasons"]}


def _on(result, day, bucket="rejected_slots"):
    return [c for c in result[bucket] if c["date"] == day]


# --- windows -------------------------------------------------------------------------------


def test_windows_include_short_gaps_merge_overlaps_clip_horizon_and_report_occupied_days():
    problem = {"start_date": "2026-10-03", "end_date": "2026-10-04", "club_busy_intervals": {"Alfa": [
        {"date": "2026-10-03", "start": "07:00", "end": "09:00"},  # clipped by the 08:00 horizon
        {"date": "2026-10-03", "start": "08:30", "end": "11:00"},
        {"date": "2026-10-03", "start": "12:30", "end": "19:00"},
        {"date": "2026-10-04", "start": "06:00", "end": "22:00", "availability": "movable_busy"},
    ]}}
    windows, occupied = calendar_windows(problem, "Alfa", "08:00", "20:00")
    assert [(w["date"], w["free_interval"], w["minutes"]) for w in windows] == [
        ("2026-10-03", {"start": "11:00", "end": "12:30"}, 90),
        ("2026-10-03", {"start": "19:00", "end": "20:00"}, 60),
    ]
    assert occupied == ["2026-10-04"]  # movable ice is not free ice
    with pytest.raises(ValueError):
        calendar_windows(problem, "Alfa", "20:00", "08:00")


# --- P1-01 coverage ---------------------------------------------------------------------------


def test_trusted_but_uncovered_date_is_never_verified_free_and_stays_a_diagnostic(tmp_path: Path):
    root = _seed(tmp_path)
    _edit(root, problem_update=lambda p: _cover(p, end="2026-10-09"))
    result = _search(root)

    covered = _on(result, "2026-10-04", "feasible_slots")
    assert covered and covered[0]["evidence_state"]["state"] == "covered"
    uncovered = [c for w in result["windows"] if w["date"] >= "2026-10-11" for c in w["candidates"]]
    assert uncovered
    for candidate in uncovered:
        assert candidate["evidence_state"]["state"] == "not_covered"
        assert "calendar_date_not_covered" in _codes(candidate)
        assert "calendar_evidence_untrusted" not in _codes(candidate)
        assert not candidate["feasible"]
        # The independent move verdict is preserved: coverage is not a move gate.
        assert candidate["move_verdict"]["checks"]


def test_untrusted_missing_and_uncovered_are_distinguished_by_the_booking_owner(tmp_path: Path):
    root = _seed(tmp_path)
    problem = json.loads(json.dumps(CanonicalSeasonStore(root).load(SEASON).schedule["verification_context"]["problem"]))
    day = "2026-10-04"
    assert date_support(host_calendar_source(problem, "Alfa"), day)["state"] == "covered"
    problem["club_calendar_status"]["Alfa"] = "untrusted"
    assert date_support(host_calendar_source(problem, "Alfa"), day)["state"] == "untrusted"
    del problem["club_calendar_status"]["Alfa"]
    assert date_support(host_calendar_source(problem, "Alfa"), day)["state"] == "missing"
    problem["club_calendar_status"]["Alfa"] = "known"
    problem["club_source_integrity"]["Alfa"] = "partial"
    support = date_support(host_calendar_source(problem, "Alfa"), day)
    assert support["state"] == "not_covered" and "source_integrity_not_complete" in support["reasons"]


def test_untrusted_evidence_blocks_the_slot_and_a_retime_there_needs_its_own_decision(tmp_path: Path):
    root = _seed(tmp_path)
    _edit(root, problem_update=lambda p: p["club_calendar_status"].update(Alfa="untrusted"))
    result = _search(root)
    assert result["windows"] and not result["feasible_slots"]
    assert not [c for c in result["rejected_slots"] if c["move_verdict"]["applicable"]]
    # The tournament already sits at the untrusted host; that does not clear another slot there.
    only_evidence = [c for c in result["rejected_slots"] if c["move_verdict"]["blockers"] == ["consequences_acceptable"]]
    assert only_evidence
    for candidate in only_evidence:
        assert candidate["verdict"]["blockers"] == ["calendar_evidence_untrusted", "consequences_acceptable"]
        assert candidate["verdict"]["status"] == "blocked" and candidate["applicable"] is False


# --- P1-02 preconditions ----------------------------------------------------------------------


def _cross_half_root(tmp_path: Path) -> Path:
    root = _seed(tmp_path)
    def widen(schedule):
        schedule["plan"]["end_date"] = "2027-02-28"
    def problem(p):
        p["end_date"] = "2027-02-28"
        _cover(p, end="2027-02-28")
    _edit(root, schedule_update=widen, problem_update=problem)
    add_banned_date(season=SEASON, date="2027-01-09", request_id="ban-1", root=root, actor="tester")
    return root


def test_cross_half_refusal_is_reported_with_independent_failures_and_never_applicable(tmp_path: Path):
    root = _cross_half_root(tmp_path)
    before = _tree_bytes(root)
    result = _search(root)
    jan = _on(result, "2027-01-09")
    assert jan
    for candidate in jan:
        assert {"crosses_planning_half", "banned_date_used"} <= _codes(candidate)
        assert candidate["verdict"]["blockers"].count("move_preconditions") == 1
        assert candidate["move_verdict"]["status"] == "blocked" and not candidate["applicable"]
    assert _tree_bytes(root) == before


def test_cross_half_permission_changes_only_the_precondition_and_matches_ordinary_dry_run(tmp_path: Path):
    root = _cross_half_root(tmp_path)
    service = CanonicalSeasonService(root=root)
    denied = _search(root)
    allowed = _search(root, allow_cross_half=True)
    day = "2027-01-16"
    assert "crosses_planning_half" in _codes(_on(denied, day)[0] if _on(denied, day) else _on(denied, day, "feasible_slots")[0])
    slot = (_on(allowed, day, "feasible_slots") or _on(allowed, day))[0]
    assert "crosses_planning_half" not in _codes(slot)
    arguments = {key: slot[key] for key in ("date", "start_time", "host_club", "arena")}
    ordinary = summarize_move_dry_run(service, season=SEASON, tournament_id="u10-a", allow_cross_half=True, **arguments)
    assert slot["move_verdict"] == ordinary["verdict"]
    # Without permission the ordinary dry-run refuses with the very message discovery reports.
    with pytest.raises(SeasonStateError, match="crosses planning half") as refused:
        summarize_move_dry_run(service, season=SEASON, tournament_id="u10-a", **arguments)
    denied_slot = [c for w in denied["windows"] for c in w["candidates"] if c["date"] == day][0]
    message = next(r["message"] for r in denied_slot["reasons"] if r["code"] == "crosses_planning_half")
    assert message == str(refused.value)


def test_apply_path_still_refuses_cross_half_and_collection_is_opt_in(tmp_path: Path):
    root = _cross_half_root(tmp_path)
    service = CanonicalSeasonService(root=root)
    before = _tree_bytes(root)
    for dry_run in (False, True):
        with pytest.raises(SeasonStateError, match="crosses planning half"):
            service.move_tournament(season=SEASON, tournament_id="u10-a", date="2027-01-16", dry_run=dry_run)
    with pytest.raises(SeasonStateError, match="crosses planning half"):
        summarize_move_dry_run(service, season=SEASON, tournament_id="u10-a", date="2027-01-16", collect_preconditions=False)
    # Diagnostics are not permission: even an internal caller cannot collect its
    # way past the construction refusal on a real apply.
    with pytest.raises(SeasonStateError, match="crosses planning half"):
        move_tournament(service, season=SEASON, tournament_id="u10-a", date="2027-01-16",
                        diagnostics=MoveDiagnostics(collect_preconditions=True))
    assert _tree_bytes(root) == before


def test_unrelated_construction_refusals_stay_refusals_and_block_the_slot(tmp_path: Path, monkeypatch):
    root = _seed(tmp_path)
    with pytest.raises(SeasonStateError, match="start time|HH:MM|Invalid"):
        summarize_move_dry_run(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a",
                               date="2026-10-04", start_time="25:99", collect_preconditions=True)

    def refuse(*args, **kwargs):
        raise MoveConstructionRefused("synthetic construction refusal")

    monkeypatch.setattr(slot_search, "summarize_move_dry_run", refuse)
    result = _search(root)
    assert result["rejected_slots"] and not result["feasible_slots"]
    for candidate in result["rejected_slots"]:
        assert candidate["verdict"]["blockers"] == ["move_precondition"] and not candidate["feasible"]
        assert candidate["reasons"][0]["message"] == "synthetic construction refusal"


# --- P1-03 one verdict -------------------------------------------------------------------------


def test_slot_verdict_requires_explicit_success_and_keeps_lock_conditionality():
    gates = {name: True for name in ("schedule_acceptable", "consequences_acceptable", "change_protection_acceptable", "request_constraints_acceptable")}
    ok = {"status": "safe_to_apply", "applicable": True, "blockers": [], "checks": gates, "not_evaluated": ["guest_reservation_integrity"]}
    assert slot_verdict(ok, [])["status"] == "feasible" and slot_verdict(ok, [])["applicable"]
    locked = {"status": "blocked", "applicable": False, "blockers": ["would_require_unapprove_first"], "checks": gates, "not_evaluated": []}
    cond = slot_verdict(locked, [])
    assert (cond["status"], cond["feasible"], cond["applicable"], cond["requires_unapprove"]) == ("feasible_after_unapprove", True, False, True)
    for move in (
        {"status": "no_change", "applicable": False, "blockers": [], "checks": {}, "not_evaluated": []},
        {"status": "mystery", "applicable": False, "blockers": [], "checks": gates, "not_evaluated": []},
        {**ok, "checks": {"schedule_acceptable": True}},
        {"status": "blocked", "applicable": False, "blockers": ["schedule_acceptable"], "checks": gates, "not_evaluated": []},
    ):
        verdict = slot_verdict(move, [])
        assert verdict["status"] == "blocked" and not verdict["feasible"] and verdict["blockers"]
    extra = slot_verdict(ok, [{"code": "calendar_date_not_covered"}])
    assert extra["blockers"] == ["calendar_date_not_covered"] and not extra["feasible"]


def test_every_slot_verdict_is_consistent_with_its_blockers_reasons_and_move_verdict(tmp_path: Path):
    root = _seed(tmp_path, {"u10-a": LOCK})
    result = _search(root)
    assert result["feasible_slots"] and result["rejected_slots"]
    for candidate in [*result["feasible_slots"], *result["rejected_slots"]]:
        verdict = candidate["verdict"]
        assert verdict["feasible"] == candidate["feasible"] == (not verdict["blockers"])
        assert candidate["applicable"] == verdict["applicable"] is False  # tournament is locked
        assert verdict["requires_unapprove"] == candidate["requires_unapprove"] is True
        assert verdict["status"] == ("feasible_after_unapprove" if verdict["feasible"] else "blocked")
        reasons = {r["code"] for r in candidate["reasons"]} | {r["gate"] for r in candidate["reasons"]}
        assert set(verdict["blockers"]) <= reasons
        if candidate["feasible"]:
            assert candidate["move_verdict"]["blockers"] == ["would_require_unapprove_first"]


# --- P1-04 snapshot ---------------------------------------------------------------------------


def test_all_evaluations_read_one_pinned_snapshot_and_nothing_can_commit(tmp_path: Path, monkeypatch):
    root = _seed(tmp_path)
    seen = []
    real = slot_search.summarize_move_dry_run

    def spy(service, **kwargs):
        assert isinstance(service, PinnedSeasonService)
        seen.append(service.load(SEASON))
        return real(service, **kwargs)

    monkeypatch.setattr(slot_search, "summarize_move_dry_run", spy)
    monkeypatch.setattr(CanonicalSeasonStore, "write", lambda *a, **k: pytest.fail("persistence invoked"))
    monkeypatch.setattr(CanonicalSeasonService, "refresh_calendars", lambda *a, **k: pytest.fail("refresh invoked"))
    from tournament_scheduler.planning.season_planner import SeasonPlanner
    monkeypatch.setattr(SeasonPlanner, "__init__", lambda *a, **k: pytest.fail("planner invoked"))
    before = _tree_bytes(root)
    _search(root)
    assert seen and all(snapshot is seen[0] for snapshot in seen)
    assert _tree_bytes(root) == before
    pinned = PinnedSeasonService(seen[0])
    for name in ("move_tournament", "_commit", "store"):
        assert not hasattr(pinned, name)


@pytest.mark.parametrize("change", ["calendar_evidence", "decisions"])
def test_evidence_or_decisions_changing_mid_discovery_is_refused(tmp_path: Path, monkeypatch, change):
    root = _seed(tmp_path)
    real, calls = slot_search.summarize_move_dry_run, []

    def mutate_then_run(service, **kwargs):
        if not calls:
            if change == "calendar_evidence":  # a calendar refresh: the canonical revision does not move
                _edit(root, problem_update=lambda p: p["club_busy_intervals"].update(Alfa=[{"date": "2026-10-04", "start": "08:00", "end": "20:00"}]))
            else:
                add_banned_date(season=SEASON, date="2026-10-11", request_id="late-ban", root=root, actor="tester")
        calls.append(1)
        return real(service, **kwargs)

    monkeypatch.setattr(slot_search, "summarize_move_dry_run", mutate_then_run)
    with pytest.raises(SeasonStateError, match="changed during slot discovery"):
        _search(root)
    assert len(calls) > 1  # discovery ran to the end on its pinned snapshot, then refused the mixed result


def test_refreshed_calendar_evidence_changes_windows_and_verdicts(tmp_path: Path):
    root = _seed(tmp_path)
    first = _search(root)
    assert _on(first, "2026-10-04", "feasible_slots")
    _edit(root, problem_update=lambda p: p["club_busy_intervals"].update(Alfa=[{"date": "2026-10-04", "start": "09:00", "end": "19:00"}]))
    second = _search(root)
    windows = [w["free_interval"] for w in second["windows"] if w["date"] == "2026-10-04"]
    assert windows == [{"start": "08:00", "end": "09:00"}, {"start": "19:00", "end": "20:00"}]
    assert not _on(second, "2026-10-04", "feasible_slots")
    assert {"interval_too_short"} <= set().union(*(_codes(c) for c in _on(second, "2026-10-04")))
    assert first["evidence_token"] != second["evidence_token"]


def test_active_decision_overlays_ban_and_request_constraint_block_slots(tmp_path: Path):
    root = _seed(tmp_path)
    add_banned_date(season=SEASON, date="2026-10-04", request_id="ban-a", root=root, actor="tester")
    add_request_constraint(
        season=SEASON, type="team_unavailable", request_id="alfa-away",
        teams=[{"club": "Alfa", "label": "Alfa 1", "age_group": "U10"}],
        date_from="2026-10-11", date_to="2026-10-11", root=root, actor="tester",
    )
    result = _search(root)
    banned = _on(result, "2026-10-04")
    assert banned and all("banned_date_used" in _codes(c) for c in banned)
    away = _on(result, "2026-10-11")
    assert away and all("request_constraints_acceptable" in c["verdict"]["blockers"] for c in away)
    assert any(r["code"] == "team_unavailable" for c in away for r in c["reasons"])


# --- arena/ice conflict plus other blockers -------------------------------------------------


def test_fixed_busy_ice_conflict_is_reported_with_team_and_holiday_failures(tmp_path: Path):
    from itertools import combinations
    tournaments = _full_roster_tournaments()
    # Interval verification needs actual playing rounds, not the empty-game
    # fixtures used by the compact move-summary tests.
    for tournament in tournaments:
        tournament["games"] = [
            {"home": home["label"], "away": away["label"], "round_number": index}
            for index, (home, away) in enumerate(combinations(tournament["teams"], 2), 1)
        ]
    root = _seed(tmp_path, tournaments=tournaments)
    def update(problem):
        problem["date_exclusions"] = [{"date": "2026-10-10", "reason": "holiday"}]
        problem["club_busy_intervals"] = {"Alfa": [{"date": "2026-10-10", "start": "09:00", "end": "19:00"}]}
    _edit(root, problem_update=update)
    result = _search(root)
    slots = _on(result, "2026-10-10")
    assert slots
    for candidate in slots:
        assert {"holiday_date_used", "interval_too_short", "duplicate_participation_same_date"} <= _codes(candidate)
        assert "schedule_acceptable" in candidate["verdict"]["blockers"]
    overlapping = next(c for c in slots if c["start_time"] == "08:00")
    assert "fixed_busy_placement" in _codes(overlapping)
    assert "consequences_acceptable" in overlapping["verdict"]["blockers"]


# --- ranking, locked equivalence, consequences -----------------------------------------------


def test_exact_ranking_order_and_tie_breaks(tmp_path: Path):
    root = _seed(tmp_path)
    result = _search(root, hosts=[("Bravo", "Bravo Arena")])
    order = [(c["date"], c["start_time"], c["host_club"]) for c in result["feasible_slots"]]
    assert order[:5] == [
        ("2026-10-03", "08:00", "Alfa"),  # same date, nearest start among alternatives
        ("2026-10-04", "10:00", "Alfa"), ("2026-10-04", "08:00", "Alfa"),  # start tie-break
        ("2026-10-11", "10:00", "Alfa"), ("2026-10-11", "08:00", "Alfa"),
    ]
    hosts = [host for _, _, host in order]
    assert hosts == sorted(hosts, key=lambda host: host != "Alfa")  # original host before any other host
    assert order[hosts.index("Bravo")] == ("2026-10-03", "10:00", "Bravo")
    def key(c):
        return (c["host_club"] != "Alfa", abs((date.fromisoformat(c["date"]) - date(2026, 10, 3)).days), abs(int(c["start_time"][:2]) - 10), c["date"], c["start_time"], c["host_club"], c["arena"])
    assert order == [(c["date"], c["start_time"], c["host_club"]) for c in sorted(result["feasible_slots"], key=key)]
    current = [c for c in result["rejected_slots"] if (c["date"], c["start_time"], c["host_club"]) == ("2026-10-03", "10:00", "Alfa")]
    assert current and current[0]["verdict"]["blockers"] == ["move_status_no_change"]


def test_locked_and_unlocked_slots_differ_only_by_the_lock_including_consequences(tmp_path: Path):
    locked_root = _seed(tmp_path / "locked", {"u10-a": LOCK})
    open_root = _seed(tmp_path / "open")
    before = _tree_bytes(locked_root)
    locked, plain = _search(locked_root), _search(open_root)
    assert _tree_bytes(locked_root) == before
    def key(c):
        return (c["date"], c["start_time"], c["host_club"])
    assert [key(c) for c in locked["feasible_slots"]] == [key(c) for c in plain["feasible_slots"]]
    for lock, free in zip(locked["feasible_slots"], plain["feasible_slots"]):
        assert lock["consequences"] == free["consequences"] and lock["consequences"]["affected_teams"]
        assert lock["reasons"] == free["reasons"] == []
        assert (lock["applicable"], lock["verdict"]["status"]) == (False, "feasible_after_unapprove")
        assert (free["applicable"], free["verdict"]["status"]) == (True, "feasible")


def test_consequences_come_from_the_evaluated_candidate_not_a_second_verification(tmp_path: Path, monkeypatch):
    from tournament_scheduler.application.canonical_season import placements
    root = _seed(tmp_path)
    calls = []
    real = placements.verify_canonical_candidate
    monkeypatch.setattr(placements, "verify_canonical_candidate", lambda *a, **k: calls.append(1) or real(*a, **k))
    result = _search(root)
    unchanged = [c for w in result["windows"] for c in w["candidates"] if "move_status_no_change" in c["verdict"]["blockers"]]
    assert len(unchanged) == 1  # the current placement is evaluated but is not an alternative
    # Baseline + candidate verification per changed slot; the consequence preview never reruns it.
    assert len(calls) == 2 * (result["enumeration"]["evaluated"] - len(unchanged))
    slot = result["feasible_slots"][0]
    direct = preview_canonical_operation(
        CanonicalSeasonService(root=root), operation="move", season=SEASON, tournament_id="u10-a",
        date=slot["date"], start_time=slot["start_time"], host_club=slot["host_club"], arena=slot["arena"],
    )
    assert slot["consequences"] == direct["consequences"]


# --- P1-05 evidence age -----------------------------------------------------------------------


def test_source_age_reuses_freshness_owner_per_source_with_one_observation_time(tmp_path: Path):
    root = _seed(tmp_path)
    def evidence(schedule):
        schedule["verification_context"]["calendar_evidence"] = {"refreshed_at": "2026-10-02T11:00:00+00:00", "sources": [
            {"club": "Alfa", "name": "old", "type": "ics", "url": "u1", "fetched_at": "2026-09-30T12:00:00+00:00"},
            {"club": "Alfa", "name": "future", "type": "ics", "url": "u2", "fetched_at": "2026-10-03T12:00:00+00:00"},
            {"club": "Alfa", "name": "missing", "type": "ics", "url": "u3"},
            {"club": "Alfa", "name": "offset", "type": "ics", "url": "u4", "fetched_at": "2026-10-02T14:00:00+02:00"},
        ]}
    _edit(root, schedule_update=evidence)
    result = _search(root)
    host = result["hosts"][0]["evidence"]
    rows = {row["name"]: row for row in host["sources"]}
    assert host["observed_at"] == NOW.isoformat()
    assert (rows["old"]["age_hours"], rows["old"]["freshness_reason"]) == (48.0, "stale_calendar_evidence")
    assert (rows["future"]["age_hours"], rows["future"]["freshness_reason"]) == (None, "scrape_time_in_future")
    assert rows["missing"]["freshness_reason"] == "scrape_time_missing" and rows["missing"]["age_hours"] is None
    assert (rows["offset"]["age_hours"], rows["offset"]["freshness_reason"]) == (0.0, "fresh")
    assert {"old: stale_calendar_evidence", "future: scrape_time_in_future", "missing: scrape_time_missing"} <= set(host["warnings"])
    # Age is advisory: stale evidence alone does not make a slot infeasible.
    assert result["feasible_slots"]


def test_no_per_source_provenance_is_reported_as_unknown_age(tmp_path: Path):
    result = _search(_seed(tmp_path))
    evidence = result["hosts"][0]["evidence"]
    assert evidence["sources"] == []
    assert any("age unknown" in warning for warning in evidence["warnings"])


# --- P2 findings -----------------------------------------------------------------------------


def test_enumeration_is_never_claimed_exhaustive_and_empty_results_say_so(tmp_path: Path):
    root = _seed(tmp_path)
    result = _search(root)
    assert result["enumeration"]["exhaustive"] is False and "complete" not in result
    assert result["enumeration"]["configured_enumeration_complete"] is True
    assert result["empty_result_meaning"] is None
    _edit(root, problem_update=lambda p: p["club_calendar_status"].update(Alfa="untrusted"))
    empty = _search(root)
    assert not empty["feasible_slots"] and "does not prove no alternative exists" in empty["empty_result_meaning"]


def test_truncation_keeps_nearest_slots_and_is_explicit(tmp_path: Path, monkeypatch):
    root = _seed(tmp_path)
    monkeypatch.setattr(slot_search, "MAX_EVALUATED_SLOTS", 3)
    result = _search(root)
    enum = result["enumeration"]
    assert enum["truncated"] and enum["configured_enumeration_complete"] is False and enum["evaluated"] == 3
    assert enum["unevaluated_count"] == len(result["unevaluated_slots"]) > 0
    assert max(c["date"] for w in result["windows"] for c in w["candidates"]) <= "2026-10-11"


def test_host_and_arena_combinations_are_validated_and_conflicts_rejected(tmp_path: Path):
    root = _seed(tmp_path)
    assert _search(root, hosts=[("Bravo", "Bravo Arena"), ("Bravo", "Bravo Arena")])["hosts"][1]["host_club"] == "Bravo"
    for hosts, message in (
        ([("Bravo", "Bravo Arena"), ("Bravo", "Other Arena")], "Conflicting arenas"),
        ([("Alfa", "Different Arena")], "Conflicting arenas"),
        ([("Bravo", "Kongsberghallen")], "belongs to"),
        ([("", "Bravo Arena")], "club and an explicit arena"),
    ):
        with pytest.raises(ValueError, match=message):
            _search(root, hosts=hosts)
    result = _search(root, hosts=[("Bravo", "Bravo Arena")])
    assert {h["evidence_scope"] for h in result["hosts"]} == {"host_club"}
    assert {w["evidence_scope"] for w in result["windows"]} == {"host_club"}


def test_cancelled_tournament_keeps_window_evidence_without_evaluating_or_writing(tmp_path: Path):
    tournaments = _full_roster_tournaments()
    tournaments[0]["cancelled"] = True
    root = _seed(tmp_path, tournaments=tournaments)
    before = _tree_bytes(root)
    result = _search(root)
    assert _tree_bytes(root) == before
    assert not result["feasible_slots"] and not result["rejected_slots"]
    assert result["windows"] and all(w["reasons"][0]["code"] == "cancelled" for w in result["windows"])


def test_unknown_tournament_is_refused(tmp_path: Path):
    with pytest.raises(SeasonStateError, match="Unknown tournament"):
        _search(_seed(tmp_path), tournament_id="missing")


def test_cli_json_text_and_argument_errors(tmp_path: Path, capsys):
    from tournament_scheduler.cli.rvv_cli import main
    root = _seed(tmp_path)
    before = _tree_bytes(root)
    args = ["season", "slot-candidates", "--season", SEASON, "--root", str(root), "--tournament-id", "u10-a", "--as-of", "2026-10-02"]
    assert main([*args, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["feasible_slots"] and payload["enumeration"]["exhaustive"] is False
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "not exhaustive" in text and "Feasible slots" in text and "Rejected slots" in text
    assert "{'" not in text and text.lower().count("no change") <= 1
    assert main([*args, "--host", "bad"]) == 2
    assert main([*args, "--host", "Bravo=A", "--host", "Bravo=B"]) == 2
    assert _tree_bytes(root) == before


def test_human_output_groups_reasons_and_shows_freshness_warnings(tmp_path: Path, capsys):
    from tournament_scheduler.cli.rvv_cli import main
    root = _seed(tmp_path)
    assert main(["season", "slot-candidates", "--season", SEASON, "--root", str(root), "--tournament-id", "u10-a", "--as-of", "2026-10-02"]) == 0
    text = capsys.readouterr().out
    assert "age unknown" in text  # freshness warning
    assert "duplicate_participation_same_date:" in text  # grouped by reason with counts
    assert text.count("duplicate_participation_same_date") == 1


# --- played days and the cost of a rejected slot ------------------------------------------------


def test_played_days_are_never_offered(tmp_path: Path):
    root = _seed(tmp_path)
    everything = {w["date"] for w in _search(root)["windows"]}
    cutoff = date(2026, 10, 10)
    assert min(everything) < cutoff.isoformat()
    assert {w["date"] for w in _search(root, as_of=cutoff)["windows"]} == {
        day for day in everything if day >= cutoff.isoformat()
    }


def test_current_booking_state_is_computed_once_and_only_when_a_slot_is_feasible(tmp_path: Path, monkeypatch):
    calls = []
    original = slot_search.booking_states
    monkeypatch.setattr(slot_search, "booking_states", lambda *args: calls.append(1) or original(*args))
    root = _seed(tmp_path)
    assert len(_search(root)["feasible_slots"]) > 1
    assert len(calls) == 1

    calls.clear()
    _edit(root, problem_update=lambda p: p["club_calendar_status"].update(Alfa="untrusted"))
    assert not _search(root)["feasible_slots"]
    assert calls == []
