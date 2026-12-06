"""Hermetic properties for placement-only approvals and booked-reality status.

Revision-bound rejection and export properties live in the focused revision
module; legal baseline construction is shared without importing test modules.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from tournament_scheduler.application.canonical_season.store_facade import (
    approve_tournament,
    load_decisions,
    load_schedule,
    swap_participants,
    booking_status_report,
    confirm_calendar_booking,
    reconcile_calendar_bookings,
    release_calendar_booking,
    calendar_booking_candidates,
)
from tests.hypothesis_canonical_fixtures import (
    _host_a_problem,
    _promote,
    _tournament,
    _valid_tournaments_for_promotion,
)


@given(approve_first=st.booleans())
@settings(max_examples=10, deadline=None, derandomize=True)
def test_placement_only_approval_allows_participant_edits(approve_first):
    """Placement approval leaves participants unlocked; swaps exercise the edit."""
    with tempfile.TemporaryDirectory(prefix="hypothesis_canonical_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tournaments = _valid_tournaments_for_promotion()[:3]
        root = _promote(tmp_path, tournaments)

        if approve_first:
            approve_tournament(
                season="2026-2027",
                tournament_id="t1",
                root=root,
                actor="booker",
            )

        decisions = load_decisions("2026-2027", root=root)
        record = decisions["decisions"]["t1"]
        if approve_first:
            assert record["status"] == "approved"
            assert record["placement_locked"] is True
            assert record["participants_locked"] is False, (
                "placement-only approval must not lock participants"
            )
        else:
            assert record["status"] == "pending_review"
            assert record["placement_locked"] is False
            assert record["participants_locked"] is False


@given(swap_t1_t2=st.booleans(), swap_t2_t3=st.booleans())
@settings(max_examples=10, deadline=None, derandomize=True)
def test_swap_participants_between_approved_tournaments(swap_t1_t2, swap_t2_t3):
    """Placement-approved tournaments allow non-host participant swaps."""
    with tempfile.TemporaryDirectory(prefix="hypothesis_canonical_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tournaments = _valid_tournaments_for_promotion()[:3]
        root = _promote(tmp_path, tournaments)

        for t_id in ["t1", "t2", "t3"]:
            approve_tournament(
                season="2026-2027",
                tournament_id=t_id,
                root=root,
                actor="booker",
            )

        decisions = load_decisions("2026-2027", root=root)
        for t_id in ["t1", "t2", "t3"]:
            record = decisions["decisions"][t_id]
            assert record["status"] == "approved"
            assert record["placement_locked"] is True
            assert record["participants_locked"] is False

        if swap_t1_t2:
            result = swap_participants(
                season="2026-2027",
                tournament_a_id="t1",
                team_a_label="B1",
                tournament_b_id="t2",
                team_b_label="E1",
                root=root,
                actor="tester",
                note="participant swap under placement-only approval",
            )
            assert "error" not in str(result).lower()

        if swap_t2_t3:
            result = swap_participants(
                season="2026-2027",
                tournament_a_id="t2",
                team_a_label="F1",
                tournament_b_id="t3",
                team_b_label="H1",
                root=root,
                actor="tester",
                note="participant swap under placement-only approval",
            )
            assert "error" not in str(result).lower()


@given(
    cancel_t2=st.booleans(),
    confirm_t1=st.booleans(),
    reconcile_after=st.booleans(),
)
@settings(max_examples=30, deadline=None, derandomize=True)
def test_cancelled_tournament_never_confirmed_booked(cancel_t2, confirm_t1, reconcile_after):
    """Cancellation excludes a tournament across confirmation/reconciliation."""
    with tempfile.TemporaryDirectory(prefix="hypothesis_booking_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tournaments = _valid_tournaments_for_promotion()
        root = _promote(tmp_path, tournaments)

        problem = _host_a_problem([
            {"date": "2026-09-12", "start": "10:00", "end": "12:00", "availability": "fixed_busy", "calendar_event": "Miniputt U10"},
            {"date": "2026-09-19", "start": "10:00", "end": "12:00", "availability": "fixed_busy", "calendar_event": "Miniputt U10"},
        ])

        if confirm_t1:
            candidates = calendar_booking_candidates(season="2026-2027", root=root, club="A", problem=problem)
            event_fp = candidates["booking_candidates"][0]["calendar_event"]["fingerprint"]
            confirm_calendar_booking(
                season="2026-2027",
                root=root,
                event_fingerprint=event_fp,
                tournament_id="t1",
                problem=problem,
                note="Confirmed booking",
            )

        if cancel_t2:
            schedule_path = root / "2026-2027" / "schedule.json"
            schedule = load_schedule("2026-2027", root=root)
            for t in schedule["plan"]["tournaments"]:
                if t["id"] == "t2":
                    t["cancelled"] = True
                    t["cancellation_reason"] = "arena unavailable"
            schedule_path.write_text(json.dumps(schedule), encoding="utf-8")

        if reconcile_after:
            result = reconcile_calendar_bookings(
                season="2026-2027",
                root=root,
                club="A",
                actor="booker",
                note="reconcile",
                problem=problem,
            )
            for row in result["classified"]:
                if row["tournament_id"] == "t2" and cancel_t2:
                    assert row["status"] != "confirmed_booked", (
                        f"Cancelled tournament t2 has status {row['status']}, "
                        "expected not confirmed_booked"
                    )

        report = booking_status_report(season="2026-2027", root=root, problem=problem)
        confirmed_booked = [r for r in report["tournaments"] if r["status"] == "confirmed_booked"]
        confirmed_booked_ids = {r["tournament_id"] for r in confirmed_booked}

        if cancel_t2:
            assert "t2" not in confirmed_booked_ids, (
                f"Cancelled tournament t2 appears in confirmed_booked: {confirmed_booked_ids}"
            )


@given(cancel_after_confirm=st.booleans(), release_before_cancel=st.booleans())
@settings(max_examples=20, deadline=None, derandomize=True)
def test_cancelled_after_confirmation_not_booked(cancel_after_confirm, release_before_cancel):
    """Cancelled confirmed/released tournaments never remain confirmed booked."""
    with tempfile.TemporaryDirectory(prefix="hypothesis_booking_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        root = _promote(tmp_path, [_tournament("t1")])
        problem = _host_a_problem([
            {"date": "2026-09-12", "start": "10:00", "end": "12:00", "availability": "fixed_busy", "calendar_event": "Miniputt U10"},
        ])
        candidates = calendar_booking_candidates(season="2026-2027", root=root, club="A", problem=problem)
        event_fp = candidates["booking_candidates"][0]["calendar_event"]["fingerprint"]
        confirm_calendar_booking(
            season="2026-2027",
            root=root,
            event_fingerprint=event_fp,
            tournament_id="t1",
            problem=problem,
            note="Confirmed booking",
        )

        if release_before_cancel:
            release_calendar_booking(
                season="2026-2027",
                root=root,
                event_fingerprint=event_fp,
                tournament_id="t1",
                note="release before cancel",
            )

        if cancel_after_confirm:
            schedule_path = root / "2026-2027" / "schedule.json"
            schedule = load_schedule("2026-2027", root=root)
            for t in schedule["plan"]["tournaments"]:
                if t["id"] == "t1":
                    t["cancelled"] = True
                    t["cancellation_reason"] = "arena unavailable"
            schedule_path.write_text(json.dumps(schedule), encoding="utf-8")

        report = booking_status_report(season="2026-2027", root=root, problem=problem)
        for row in report["tournaments"]:
            if row["tournament_id"] == "t1" and cancel_after_confirm:
                assert row["status"] != "confirmed_booked", (
                    f"Cancelled tournament t1 is reported as {row['status']}"
                )
