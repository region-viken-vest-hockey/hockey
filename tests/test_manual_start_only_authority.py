"""A club can state only a start time without inventing an end (#869 item 4).

A club-wide or manual source may explicitly state the booking start while
leaving the end unstated. The start is then the source's explicit authority,
and the end stays proposal-derived. The manual record keeps exactly what was
stated, so no end is fabricated. The derived end is never persisted as
accepted source evidence, so it keeps following the proposal. A start-only
statement cannot create a planning-floor exception: a short booking needs an
explicit stated window.
"""

from __future__ import annotations

import pytest

from tournament_scheduler.application.canonical_season.store_facade import (
    booking_status_report,
    load_decisions,
    load_schedule,
    set_manual_booking_assertion,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.calendar_bookings import MANUAL_BOOKING_ASSERTIONS_KEY, iter_events
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tests.test_calendar_interval_adoption_e2e import _planned_problem, _tournament_row
from tests.test_booking_assessment import _promote, _tournament
from tests.test_calendar_conflict_resolution import OTHER, OWN, SEASON, _reconciled, _tournaments
from tests.test_calendar_conflict_resolution import sealed as sealed  # noqa: F811 - shared fixture


def _proposal(minutes: int):
    problem = _planned_problem([], complete=True)
    problem["ice_time_minutes"] = {"U10": minutes}
    return problem


def _state_start(root, problem):
    set_manual_booking_assertion(
        season="2026-2027",
        root=root,
        tournament_id="t1",
        booking_status="booked",
        actor="booker",
        reference="email:kongsberg",
        stated_date="2026-09-12",
        stated_start="13:00",
        problem=problem,
    )


def test_start_only_manual_assertion_is_recorded_without_fabricating_an_end(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="15:00")])

    _state_start(root, _proposal(120))

    record = next(
        r for r in load_decisions("2026-2027", root=root)[MANUAL_BOOKING_ASSERTIONS_KEY] if r["tournament_id"] == "t1"
    )
    assert record["stated_interval"] == {"date": "2026-09-12", "start": "13:00"}


def test_start_only_statement_moves_the_effective_start_and_keeps_the_proposed_duration(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="15:00")])
    problem = _proposal(120)

    _state_start(root, problem)

    row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "t1")
    assert row["canonical_interval"]["start_time"] == "13:00"
    assert row["canonical_interval"]["end_time"] == "15:00"
    assert row["explicit_interval_fields"] == ["date", "start"]
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"][0]["start_time"] == "13:00"


def test_derived_end_does_not_pin_the_effective_interval_after_the_proposal_changes(tmp_path):
    """The derived end is a proposal assumption: a changed duration must reach the canonical interval."""
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="15:00")])
    _state_start(root, _proposal(120))

    row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=_proposal(150)), "t1")

    assert row["canonical_interval"]["start_time"] == "13:00"
    assert row["canonical_interval"]["end_time"] == "15:30"
    record = load_decisions("2026-2027", root=root)[MANUAL_BOOKING_ASSERTIONS_KEY][0]
    assert "end" not in record["stated_interval"]


def test_start_only_statement_refreshes_the_canonical_schedule_fingerprint(tmp_path):
    from tournament_scheduler.season.state import schedule_fingerprint

    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="15:00")])

    _state_start(root, _proposal(120))

    decisions = load_decisions("2026-2027", root=root)
    assert decisions["schedule_fingerprint"] == schedule_fingerprint(load_schedule("2026-2027", root=root)["plan"])


@pytest.mark.parametrize("stated", [
    {"stated_date": "2026-10-25", "stated_start": "10:15"},
    {"stated_date": "2026-10-24", "stated_start": "10:15"},
    {"stated_date": "2026-10-25", "stated_start": "9:15"},
])
def test_a_start_only_booking_is_saved_on_a_published_season_like_its_preview(sealed, capsys, stated):
    service = CanonicalSeasonService(root=sealed)
    booking = {"season": SEASON, "tournament_id": OTHER, "booking_status": "booked", "reference": "club mail", **stated}

    service.set_manual_booking_assertion(**booking, dry_run=True)
    service.set_manual_booking_assertion(**booking)

    after = _tournaments(sealed)[OTHER]
    assert (after["date"], after["start_time"]) == (stated["stated_date"], stated["stated_start"])
    # The recorded history explains the change, so the published season still reconciles.
    assert _reconciled(sealed, capsys)


@pytest.mark.parametrize("command", ["manual", "calendar"])
def test_a_preview_refuses_what_the_published_season_would_refuse(sealed, monkeypatch, command):
    service = CanonicalSeasonService(root=sealed)

    def refuse(_snapshot, *, action):
        raise SeasonStateError(f"{action} would not reconcile")

    monkeypatch.setattr(service, "_assert_published_sealed_reconciliation", refuse)
    with pytest.raises(SeasonStateError, match="would not reconcile"):
        if command == "manual":
            service.set_manual_booking_assertion(
                season=SEASON, tournament_id=OTHER, booking_status="booked", reference="club mail",
                stated_date="2026-10-25", stated_start="10:15", dry_run=True,
            )
        else:
            problem = service.load(SEASON).schedule["verification_context"]["problem"]
            event = next(e for e in iter_events(problem) if e["date"] == "2026-10-11" and e["start"] == "10:00")
            service.confirm_calendar_booking(
                season=SEASON, event_fingerprint=event["fingerprint"], tournament_id=OWN, dry_run=True
            )


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_start_only_booking_that_would_run_past_midnight_is_refused(sealed, dry_run):
    service = CanonicalSeasonService(root=sealed)
    before = _tournaments(sealed)

    with pytest.raises(SeasonStateError, match="overnight intervals are not supported"):
        service.set_manual_booking_assertion(
            season=SEASON, tournament_id=OTHER, booking_status="booked", reference="club mail",
            stated_date="2026-10-25", stated_start="23:30", dry_run=dry_run,
        )

    assert _tournaments(sealed) == before
