"""A club booking recorded before the calendar corrected its time leaves one current booking.

The hermetic season repeats a real case: a club confirmed its tournaments against the
planned time, and its calendar then listed five of them at a slightly different time.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tests.test_published_season_sealing import (
    _effective_projection,
    _init_local_repo,
    _problem,
    _publication_export,
    _tournament,
    _write_canonical,
)
from tournament_scheduler.application.canonical_season.calendars.follow_calendar import follow_calendar
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_bookings import (
    MANUAL_BOOKING_ASSERTIONS_KEY,
    booking_status_report,
    iter_events,
)
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.audit_context import build_audit_context
from tournament_scheduler.pipeline.publication_lifecycle import assert_publication_allowed, record_publication_seal
from tournament_scheduler.pipeline.stage4_export_verification import _build_export_verification_problem
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.planning.contract import extract_candidate
from tournament_scheduler.planning.verification import verify_final_candidate
from tournament_scheduler.publication.export_lifecycle import promote_export_manifest
from tournament_scheduler.publication.projection_guard import tournament_projection

SEASON = "2026-2027"
ARENA = "Ringerike ishall"

# id: (age, date, planned start, planned minutes, calendar start, calendar end)
CORRECTED = {
    "rvv-0010": ("U12", "2026-10-11", "12:20", 100, "12:20", "15:00"),
    "rvv-0085": ("U11", "2026-12-12", "12:25", 140, "12:45", "14:45"),
    "rvv-0114": ("U12", "2027-01-23", "11:45", 100, "11:55", "13:35"),
    "rvv-0170": ("JU12", "2027-03-06", "11:45", 100, "11:55", "13:35"),
    "rvv-0182": ("U12", "2027-03-13", "11:45", 100, "11:55", "13:35"),
}
UNCHANGED = "rvv-0050"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Every tournament is confirmed by the club at its planned time; five differ from the calendar."""

    root = tmp_path / "season"
    tournaments = [
        _tournament(tid, day, start, ARENA, "Ringerike", age)
        for tid, (age, day, start, *_rest) in CORRECTED.items()
    ]
    tournaments.append(_tournament(UNCHANGED, "2026-11-14", "10:00", ARENA, "Ringerike", "U12"))
    for item in tournaments:
        home, away = (team["label"] for team in item["teams"])
        item["games"] = [{"home": home, "away": away, "parallel_slot": 0, "round_number": 1}]
    problem = _problem({"tournaments": tournaments})
    problem["ice_time_minutes"].update({"U11": 140, "U12": 100, "JU12": 100})
    problem["start_date"], problem["end_date"] = "2026-09-01", "2027-04-30"
    problem["clubs"] = {"Ringerike": ARENA}
    problem["club_calendar_status"] = {"Ringerike": "known"}
    problem["club_busy_intervals"] = {
        "Ringerike": [
            {"date": day, "start": start, "end": end, "availability": "fixed_busy", "calendar_event": f"{age} Turnering"}
            for age, day, _planned, _minutes, start, end in CORRECTED.values()
        ]
    }
    _write_canonical(root, tournaments, problem=problem)
    for tid in (*CORRECTED, UNCHANGED):
        command = ["season", "booking-set", "--season", SEASON, "--root", str(root), "--tournament-id", tid]
        assert main([*command, "--status", "booked", "--reference", "club mail"]) == 0
    return root


def _load(root: Path):
    return CanonicalSeasonService(root=root).load(SEASON)


def _assertions(root: Path, tid: str) -> list[dict]:
    return [row for row in _load(root).decisions[MANUAL_BOOKING_ASSERTIONS_KEY] if row["tournament_id"] == tid]


def _confirm_each(root: Path) -> None:
    """The operator links each calendar event and names the booking record it replaces."""

    problem = _load(root).schedule["verification_context"]["problem"]
    events = {event["date"]: event for event in iter_events(problem)}
    for tid, (_age, day, *_rest) in CORRECTED.items():
        CanonicalSeasonService(root=root).confirm_calendar_booking(
            season=SEASON,
            event_fingerprint=events[day]["fingerprint"],
            tournament_id=tid,
            note="the calendar shows the actual booking",
            actor="tester",
            supersede_manual_assertion_id=_assertions(root, tid)[0]["id"],
        )


def _follow(root: Path) -> None:
    follow_calendar(CanonicalSeasonService(root=root), season=SEASON, actor="tester")


def _status(root: Path) -> dict[str, dict]:
    snapshot = _load(root)
    problem = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions)
    report = booking_status_report(problem=problem, plan=snapshot.schedule["plan"], decisions=snapshot.decisions)
    return {row["tournament_id"]: row for row in report["tournaments"]}


@pytest.mark.parametrize("correct", [_confirm_each, _follow])
def test_corrected_times_are_booked_everywhere_and_other_tournaments_are_untouched(root, tmp_path, correct) -> None:
    untouched = (_status(root)[UNCHANGED], _assertions(root, UNCHANGED), _effective_projection(root)[UNCHANGED])
    before_id = {tid: _assertions(root, tid)[0]["id"] for tid in CORRECTED}

    correct(root)

    # Booking status, read back from disk.
    status = _status(root)
    assert {tid: status[tid]["status"] for tid in CORRECTED} == dict.fromkeys(CORRECTED, "confirmed_booked")
    assert (status[UNCHANGED], _assertions(root, UNCHANGED), _effective_projection(root)[UNCHANGED]) == untouched
    for tid in CORRECTED:
        # The earlier record is kept as history and names what replaced it.
        (record,) = _assertions(root, tid)
        assert (record["id"], record["status"], record["reference"]) == (before_id[tid], "superseded", "club mail")
        assert record["superseded_by"]

    # Findings, from the verifier problem that the export builds.
    snapshot = _load(root)
    plan = snapshot.schedule["plan"]
    state = PipelineState(tmp_path / "work")
    config = {**snapshot.schedule["verification_context"]["problem"], "canonical_season_root": str(root)}
    state.write_stage(StageName.CONFIG, config, status=StageStatus.DONE)
    problem = _build_export_verification_problem(config, state)
    findings = verify_final_candidate(extract_candidate({"plan": plan}), problem)
    assert findings["ok"] is True, findings["violations"]
    assert findings["booking_feasibility_warnings"] == []

    # Export projection, and the baseline the publication records.
    projection = tournament_projection(plan, problem)
    assert projection == _effective_projection(root)
    times = {tid: (projection[tid]["start_time"], projection[tid]["end_time"]) for tid in CORRECTED}
    assert times == {tid: facts[4:] for tid, facts in CORRECTED.items()}

    # Semantic audit.
    state.write_stage(
        StageName.EXPORT,
        {
            "export_dir": str(tmp_path / "export" / "audit"),
            "output_files": {},
            "verify_result": {"ok": True, "violations": []},
            "export_fingerprint": "fp",
            "reviewed_plan": plan,
            "verification_context": {"problem": problem},
        },
        status=StageStatus.DONE,
    )
    longest = build_audit_context(work_dir=tmp_path / "work")["plan_audit_summary"]["duration_summary"]["longest_examples"]
    assert longest[0]["required_duration_minutes"] == 160
    assert longest[0]["end_time"] == "15:00"

    export_dir = _publication_export(tmp_path, root, "2026-09-21T0908", projection)
    promote_export_manifest(
        export_dir, expected_export_fingerprint="fp", source_run_id="run", pages_run_id="run-1",
        pages_bundle_fingerprint="bundle-1", pages_commit="commit-1", pages_branch="gh-pages",
    )
    _init_local_repo(tmp_path)
    assert_publication_allowed(export_dir, repo_dir=tmp_path)
    assert record_publication_seal(export_dir, repo_dir=tmp_path)["state"] == "published_sealed"
    baseline = _load(root).decisions["season_lifecycle"]["published_baseline"]["tournaments"]
    assert {row["id"]: row["start_time"] for row in baseline if row["id"] in CORRECTED} == {
        tid: facts[4] for tid, facts in CORRECTED.items()
    }


def test_an_export_from_before_the_correction_is_refused(root, tmp_path) -> None:
    stale = _publication_export(tmp_path, root, "2026-09-21T0908", copy.deepcopy(_effective_projection(root)))

    _confirm_each(root)

    with pytest.raises(RuntimeError, match="current canonical revision"):
        assert_publication_allowed(stale, repo_dir=tmp_path)


@pytest.mark.parametrize("correct", [_confirm_each, _follow])
def test_repeating_the_calendar_rule_changes_nothing(root, correct) -> None:
    correct(root)
    before = {path: path.read_bytes() for path in root.rglob("*.json")}

    _follow(root)

    assert {path: path.read_bytes() for path in root.rglob("*.json")} == before
