"""Rules-first discovery retains rejected gaps and never writes canonical state."""
from pathlib import Path
import json

from tournament_scheduler.application.canonical_season.slot_search import search_slot_candidates
from tournament_scheduler.application.canonical_season.slot_windows import calendar_windows
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, CanonicalSeasonSnapshot
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tests.test_consequence_preview import SEASON
from tests.test_move_candidates import _full_roster_tournaments, _tree_bytes
from tests.test_swap_candidates import _write


def test_windows_include_short_gaps_and_merge_overlaps():
    problem = {"start_date": "2026-10-03", "end_date": "2026-10-03", "club_busy_intervals": {"Alfa": [
        {"date": "2026-10-03", "start": "09:00", "end": "11:00"},
        {"date": "2026-10-03", "start": "10:00", "end": "12:00"},
        {"date": "2026-10-03", "start": "12:30", "end": "19:00"},
    ]}}
    windows = calendar_windows(problem, "Alfa", "08:00", "20:00")
    assert [w["free_interval"] for w in windows] == [
        {"start": "08:00", "end": "09:00"}, {"start": "12:00", "end": "12:30"}, {"start": "19:00", "end": "20:00"},
    ]


def test_slots_rank_feasible_and_keep_all_rejections_read_only(tmp_path: Path):
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    before = _tree_bytes(root)
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a")
    assert result["windows"] and result["feasible_slots"] and result["rejected_slots"]
    assert all(c["consequences"]["affected_teams"] for c in result["feasible_slots"])
    collision = [c for c in result["rejected_slots"] if c["date"] == "2026-10-10"]
    assert collision and all(c["reasons"] for c in collision)
    assert _tree_bytes(root) == before


def test_locked_slots_still_evaluate_rules_and_consequences(tmp_path: Path):
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments(), {"u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False}})
    before = _tree_bytes(root)
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a")
    assert result["feasible_slots"]
    assert all(c["requires_unapprove"] and not c["safe_to_apply"] for c in result["feasible_slots"])
    assert _tree_bytes(root) == before


def _change_problem(root, update):
    store = CanonicalSeasonStore(root)
    snapshot = store.load(SEASON)
    update(snapshot.schedule["verification_context"]["problem"])
    store.write(CanonicalSeasonSnapshot(season=SEASON, schedule=snapshot.schedule, decisions=snapshot.decisions))


def test_all_failures_include_holiday_ban_team_conflict_and_short_interval(tmp_path: Path):
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    def update(problem):
        problem["date_exclusions"] = [{"date": "2026-10-10", "reason": "holiday"}]
        problem["manual_adjustments"] = {"banned_dates": ["2026-10-10"]}
        problem["club_busy_intervals"] = {"Alfa": [{"date": "2026-10-10", "start": "09:00", "end": "19:00"}]}
    _change_problem(root, update)
    before = _tree_bytes(root)
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a")
    candidates = [c for c in result["rejected_slots"] if c["date"] == "2026-10-10"]
    assert candidates
    for candidate in candidates:
        codes = {r["code"] for r in candidate["reasons"]}
        assert "holiday_date_used" in codes
        assert "interval_too_short" in codes
        assert any("ban" in code for code in codes)
        assert "duplicate_participation_same_date" in codes
    assert _tree_bytes(root) == before


def test_unknown_calendar_is_not_free_and_extra_host_is_evaluated(tmp_path: Path):
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    _change_problem(root, lambda p: p["club_calendar_status"].update(Alfa="unknown"))
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a", hosts={"Bravo": "Bravo Arena"})
    assert {w["host_club"] for w in result["windows"]} == {"Alfa", "Bravo"}
    assert not [c for c in result["feasible_slots"] if c["host_club"] == "Alfa"]
    assert all(any(r["code"] == "calendar_evidence_untrusted" for r in c["reasons"]) for c in result["rejected_slots"] if c["host_club"] == "Alfa")


def test_cancelled_tournament_keeps_window_evidence_but_is_not_evaluated(tmp_path: Path):
    root = tmp_path / "season"
    tournaments = _full_roster_tournaments()
    tournaments[0]["cancelled"] = True
    _write(root, tournaments)
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a")
    assert not result["feasible_slots"]
    assert result["windows"] and all(w["reasons"][0]["code"] == "cancelled" for w in result["windows"])


def test_slot_rules_match_shared_move_summary_even_after_hard_failure(tmp_path: Path):
    from tests.test_move_dry_run_summary import _all_gates_failing_root, YEAR
    from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
    root = _all_gates_failing_root(tmp_path)
    before = _tree_bytes(root)
    service = CanonicalSeasonService(root=root)
    result = search_slot_candidates(service, season=YEAR, tournament_id="T1")
    candidates = [c for c in result["rejected_slots"] if c["date"] == "2026-10-17"]
    assert candidates
    for candidate in candidates:
        arguments = {key: candidate[key] for key in ("date", "start_time", "host_club", "arena")}
        summary = summarize_move_dry_run(service, season=YEAR, tournament_id="T1", **arguments)
        assert candidate["verdict"] == summary["verdict"]
        assert all(reason in candidate["reasons"] for reason in summary["reasons"])
        assert {reason["gate"] for reason in candidate["reasons"]} >= {
            "schedule_acceptable", "change_protection_acceptable", "request_constraints_acceptable",
        }
    assert _tree_bytes(root) == before


def test_refresh_evidence_uses_host_source_age_not_unrelated_refresh(tmp_path: Path):
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    store = CanonicalSeasonStore(root)
    snapshot = store.load(SEASON)
    snapshot.schedule["verification_context"]["calendar_evidence"] = {
        "refreshed_at": "2026-12-01T00:00:00+00:00",
        "sources": [{"club": "Alfa", "name": "Alfa calendar", "url": "https://example.test/calendar", "fetched_at": "2026-09-01T00:00:00+00:00"}],
    }
    store.write(snapshot)
    before = _tree_bytes(root)
    result = search_slot_candidates(CanonicalSeasonService(root=root), season=SEASON, tournament_id="u10-a")
    evidence = result["windows"][0]["evidence"]
    assert evidence["refreshed_at"] == "2026-09-01T00:00:00+00:00"
    assert evidence["age_seconds"] is not None
    assert evidence["sources"][0]["url"] == "https://example.test/calendar"
    assert _tree_bytes(root) == before


def test_cli_json_and_text(tmp_path: Path, capsys):
    from tournament_scheduler.cli.rvv_cli import main
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    before = _tree_bytes(root)
    args = ["season", "slot-candidates", "--season", SEASON, "--root", str(root), "--tournament-id", "u10-a"]
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["feasible_slots"]
    assert main(args) == 0
    assert "Calendar windows" in capsys.readouterr().out
    assert main([*args, "--host", "bad"]) == 2
    assert _tree_bytes(root) == before
