"""Read-only, revision/source-bound booking crosswalk assessment.

The assessment proposes tournament<->calendar-event relations and keeps
competing or unresolved cases visible.  It never mutates canonical state, never
confirms a booking from a bare overlap, and never claims that calendar absence
proves a tournament is unbooked.
"""

from __future__ import annotations

import json

from tournament_scheduler.booking.calendar_bookings import booking_assessment
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.application.canonical_season.store_facade import (
    booking_status_report,
    calendar_booking_assessment,
    confirm_calendar_booking,
    load_decisions,
    load_schedule,
    set_manual_booking_assertion,
)
from tournament_scheduler.testing.reviewed_export import write_reviewed_stage4_export


def _teams(club_letters=("A", "B", "C", "D")):
    return [{"club": club, "label": f"{club}1", "age_group": "U10"} for club in club_letters]


def _tournament(t_id, *, date_str="2026-09-12", arena="Arena A", host="A", start="10:00", teams=None):
    teams = teams if teams is not None else _teams((host, "B", "C", "D"))
    labels = [team["label"] for team in teams]
    games = [
        {"home": labels[i], "away": labels[j], "parallel_slot": 0, "round_number": 1}
        for i in range(len(labels))
        for j in range(i + 1, len(labels))
    ]
    return {
        "id": t_id,
        "date": date_str,
        "arena": arena,
        "age_group": "U10",
        "host_club": host,
        "teams": teams,
        "games": games,
        "start_time": start,
    }


def _plan(tournaments):
    return {"start_date": "2026-09-01", "end_date": "2027-04-30", "tournaments": tournaments}


def _promote(tmp_path, tournaments):
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    state.write_stage(StageName.PLANNING, {"plan": _plan(tournaments)}, status=StageStatus.DONE)
    write_reviewed_stage4_export(state)
    from tournament_scheduler.application.canonical_season.store_facade import promote_from_stage3

    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    return root


def _problem(events, *, status="known", complete=False, club="A", observed_window=None, integrity=None, coverage_proven=False):
    problem = {
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "teams": _teams(),
        "age_groups": ["U10"],
        "ice_time_minutes": {"U10": 120},
        "rounds_per_tournament": {"U10": 3},
        "parallel_games": {"U10": 2},
        "club_calendar_status": {club: status},
        "club_busy_intervals": {club: events},
    }
    if complete or integrity is not None:
        start, end = observed_window or ("2026-09-01", "2027-04-30")
        problem["club_source_integrity"] = {club: integrity or "complete"}
        problem["club_coverage_proven"] = {club: True if complete else bool(coverage_proven)}
        problem["club_source_integrity_details"] = {
            club: {
                "fingerprint": f"{club}-{integrity or 'complete'}",
                "requested_start": "2026-09-01",
                "requested_end": "2027-04-30",
                "observed_start": start,
                "observed_end": end,
                "event_observed_start": "2026-09-01",
                "event_observed_end": "2027-04-30",
                "event_count": len(events) if hasattr(events, "__len__") else 0,
            }
        }
    return problem


def _event(
    date_str,
    start,
    end,
    *,
    title="Miniputt U10",
    club="A",
    arena=None,
    resources=None,
):
    event = {
        "date": date_str,
        "start": start,
        "end": end,
        "availability": "fixed_busy",
        "calendar_event": title,
        "club": club,
    }
    if arena is not None:
        event["arena"] = arena
    if resources is not None:
        event["resources"] = resources
    return event


def _assess(root, problem, **kwargs):
    return calendar_booking_assessment(
        season="2026-2027", root=root, problem=problem, **kwargs
    )


def _tournament_row(result, tournament_id):
    return next(row for row in result["tournaments"] if row["tournament_id"] == tournament_id)


def test_adjacent_day_event_is_a_changed_slot_candidate(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(root, _problem([_event("2026-09-13", "10:00", "12:00")]))

    row = _tournament_row(result, "t1")
    assert row["classification"] == "proposed_changed_slot"
    assert row["proposal_is_binding"] is False
    candidate = row["candidates"][0]
    assert candidate["relation"] == "proximate_date_shift"
    assert candidate["date_delta_days"] == 1
    assert candidate["covers_current_interval"] is False


def test_same_day_non_overlapping_event_is_a_changed_slot_candidate(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="10:00")])
    result = _assess(root, _problem([_event("2026-09-12", "13:00", "15:00")]))

    row = _tournament_row(result, "t1")
    assert row["classification"] == "proposed_changed_slot"
    assert row["candidates"][0]["relation"] == "same_date_time_shift"


def test_askerhallen_regression_excludes_varner_and_surfaces_changed_time(tmp_path):
    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [
            _event("2026-09-12", "10:00", "12:00", title="Miniputt U10", arena="Varner Arena"),
            _event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen"),
        ],
        complete=True,
    )

    row = _tournament_row(_assess(root, problem), "asker-u10")

    assert row["classification"] == "proposed_changed_slot"
    assert row["candidates"][0]["relation"] == "same_date_time_shift"
    assert row["candidates"][0]["actionable"] is True
    assert row["primary_candidate_event_fingerprint"] == row["candidates"][0]["event_fingerprint"]
    conflicting = next(candidate for candidate in row["candidates"] if candidate["arena_mismatch"])
    assert conflicting["actionable"] is False

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "asker-u10")
    assert status_row["operational_state"] == "changed_slot_review"
    assert status_row["canonical_interval"] == row["canonical_interval"]
    assert status_row["latest_observed_interval"]["date"] == "2026-09-12"
    assert status_row["latest_observed_interval"]["start"] == "13:00"


def test_wrong_age_overlap_yields_to_shifted_identity_candidate(tmp_path):
    root = _promote(
        tmp_path,
        [
            _tournament(
                "skien-u10",
                date_str="2026-09-12",
                start="10:00",
                arena="Skien ishall",
                host="Skien",
            )
        ],
    )
    full_footprint = ["bane-1", "bane-2"]
    problem = _problem(
        [
            _event(
                "2026-09-12",
                "10:15",
                "12:15",
                title="U12 Skien - Stjernen",
                club="Skien",
                resources=full_footprint,
            ),
            _event(
                "2026-09-13",
                "13:15",
                "15:00",
                title="Miniputt U10",
                club="Skien",
                resources=full_footprint,
            ),
            _event(
                "2026-09-14",
                "16:30",
                "17:30",
                title="Recurring U11 16:30",
                club="Skien",
                resources=full_footprint,
            ),
        ],
        club="Skien",
    )

    row = _tournament_row(_assess(root, problem), "skien-u10")

    assert row["classification"] == "proposed_changed_slot"
    primary = row["candidates"][0]
    assert primary["title"] == "Miniputt U10"
    assert primary["actionable"] is True
    assert primary["relation"] == "proximate_date_shift"
    assert row["primary_candidate_event_fingerprint"] == primary["event_fingerprint"]
    conflicting = next(candidate for candidate in row["candidates"] if candidate["title"] == "U12 Skien - Stjernen")
    assert conflicting["age_group_conflict"] is True
    assert conflicting["overlaps_current_interval"] is True
    assert conflicting["actionable"] is False
    assert "event_title_age_group_differs" in conflicting["counterevidence"]
    context = next(candidate for candidate in row["candidates"] if candidate["title"] == "Recurring U11 16:30")
    assert context["season_context_only"] is True
    assert context["actionable"] is False

    status_row = _tournament_row(
        booking_status_report(season="2026-2027", root=root, problem=problem),
        "skien-u10",
    )
    assert status_row["operational_state"] == "changed_slot_review"
    assert status_row["latest_observed_interval"]["date"] == "2026-09-13"
    assert status_row["latest_observed_interval"]["start"] == "13:15"
    assert (
        status_row["latest_observed_interval"]["event_fingerprint"]
        == row["primary_candidate_event_fingerprint"]
    )
    # Assessment/projection are advisory and leave canonical placement intact.
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"][0]["date"] == "2026-09-12"


def test_changed_slot_provenance_uses_selected_actionable_observation(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="10:00", arena="Askerhallen")])
    problem = _problem(
        [
            # Same-day but wrong arena: visible observation, not actionable.
            _event("2026-09-12", "13:00", "15:00", arena="Varner Arena"),
            _event("2026-09-14", "09:00", "11:00", arena="Askerhallen"),
        ],
        complete=True,
    )

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "t1")

    assert status_row["operational_state"] == "changed_slot_review"
    # Provenance consumes the assessment's selected identity candidate rather
    # than independently choosing an observation by timestamp.
    assert status_row["latest_observed_interval"]["date"] == "2026-09-14"
    assert status_row["latest_observed_interval"]["start"] == "09:00"


def test_wrong_arena_observation_does_not_block_presumed_unscheduled_when_source_complete(tmp_path):
    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [_event("2026-09-12", "10:00", "12:00", title="Miniputt U10", arena="Varner Arena")],
        complete=True,
    )

    row = _tournament_row(_assess(root, problem), "asker-u10")

    assert row["classification"] == "presumed_unscheduled"
    assert row["candidates"][0]["arena_mismatch"] is True
    assert row["candidates"][0]["actionable"] is False


def test_one_event_competing_for_two_tournaments_stays_visible(tmp_path):
    root = _promote(
        tmp_path,
        [
            _tournament("t1", date_str="2026-09-12", start="10:00", arena="Arena A"),
            _tournament("t2", date_str="2026-09-13", start="10:00", arena="Arena B"),
        ],
    )
    result = _assess(root, _problem([_event("2026-09-12", "10:00", "12:00")]))

    # #853: the exact same-day event is t1's observation. A tournament on a
    # neighbouring date claims it only as a changed-date guess, so it no longer
    # makes the event a competing same-day slot.
    assert _tournament_row(result, "t1")["classification"] == "proposed_unchanged"
    event_row = result["events"][0]
    assert {c["tournament_id"] for c in event_row["candidate_tournaments"]} == {"t1", "t2"}
    # Still unassociated, so it stays an unresolved event for the operator.
    assert event_row["event_fingerprint"] in result["unresolved"]["event_fingerprints"]

    status = booking_status_report(
        season="2026-2027",
        root=root,
        problem=_problem([_event("2026-09-12", "10:00", "12:00")]),
    )
    assert "latest_observed_interval" in _tournament_row(status, "t1")


def test_group_booking_covering_two_tournaments_is_flagged(tmp_path):
    root = _promote(
        tmp_path,
        [
            _tournament("t1", date_str="2026-09-12", start="10:00", arena="Arena A"),
            _tournament(
                "t2",
                date_str="2026-09-12",
                start="12:00",
                arena="Arena B",
                teams=[
                    {"club": "A", "label": "A2", "age_group": "U10"},
                    {"club": "E", "label": "E1", "age_group": "U10"},
                    {"club": "F", "label": "F1", "age_group": "U10"},
                    {"club": "G", "label": "G1", "age_group": "U10"},
                ],
            ),
        ],
    )
    result = _assess(root, _problem([_event("2026-09-12", "09:00", "14:00")]))

    event_row = result["events"][0]
    assert event_row["group_booking"] is True
    assert event_row["covered_tournament_ids"] == ["t1", "t2"]


def test_unmatched_tournament_without_complete_coverage_is_not_a_negative_claim(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(root, _problem([_event("2026-10-30", "10:00", "12:00", title="Miniputt U12")]))

    assert _tournament_row(result, "t1")["classification"] == "unmatched"
    event_row = result["events"][0]
    assert event_row["unmatched"] is True
    # Visible as season context for the harness, but it contests nothing.
    assert event_row["candidate_count"] == 1
    assert event_row["candidate_tournaments"][0]["season_context_only"] is True
    assert result["sources"]["A"]["trusted_for_negative_claim"] is False
    assert result["counts"]["not_checkable"] == 0
    assert "confirmed_not_booked" not in json.dumps(result)


def test_complete_trusted_calendar_absence_is_presumed_unscheduled(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    # The verified navigated window deliberately differs from the source's
    # first/last-event extent so the provenance must report the former.
    problem = _problem(
        [_event("2026-10-30", "10:00", "12:00", title="Miniputt U12")],
        complete=True,
        observed_window=("2026-08-01", "2027-06-01"),
    )
    result = _assess(root, problem)

    row = _tournament_row(result, "t1")
    assert row["classification"] == "presumed_unscheduled"
    assert row["proposal_is_binding"] is False
    assert row["negative_evidence"]["reason"] == "complete_trusted_calendar_window_without_plausible_match"
    assert result["sources"]["A"]["trusted_for_negative_claim"] is True
    assert "confirmed_not_booked" not in json.dumps(result)
    # Negative evidence is unresolved work: it must be counted, not hidden.
    assert result["counts"]["presumed_unscheduled"] == 1
    assert result["counts"]["unresolved_tournaments"] == 1
    assert result["unresolved"]["tournament_ids"] == ["t1"]

    status = booking_status_report(season="2026-2027", root=root, problem=problem)
    status_row = _tournament_row(status, "t1")
    assert status_row["operational_state"] == "presumed_unscheduled"
    assert status_row["booking_assessment_classification"] == "presumed_unscheduled"
    assert status_row["negative_evidence"]["source_event_count"] == 1
    # Negative evidence must report the verified navigated window it used, not
    # the first/last-event extent.
    assert status_row["negative_evidence"]["observed_window"] == {
        "start": "2026-08-01",
        "end": "2027-06-01",
    }
    # An unrelated event must never be rendered as this tournament's observed
    # booking interval on a negative finding.
    assert "latest_observed_interval" not in status_row


def test_partial_or_uncovered_source_never_presumes_unscheduled(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-10-30", "10:00", "12:00", title="Miniputt U12")], complete=True)
    problem["club_source_integrity"] = {"A": "partial"}
    assert _tournament_row(_assess(root, problem), "t1")["classification"] == "unmatched"

    # The scraper only actually observed a short sub-window, while the source's
    # first/last event dates (here the helper's full requested range) bracket the
    # tournament window. First/last event dates must not be read as continuous
    # coverage: only the navigated/observed window may prove coverage.
    sparse = _problem(
        [_event("2026-10-30", "10:00", "12:00", title="Miniputt U12"), _event("2026-11-15", "10:00", "12:00", title="Miniputt U12")],
        complete=True,
        observed_window=("2026-09-10", "2026-09-13"),
    )
    assert _tournament_row(_assess(root, sparse), "t1")["classification"] == "unmatched"


def test_untrusted_source_fails_closed_to_not_checkable(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(root, _problem([], status="untrusted"))

    assert _tournament_row(result, "t1")["classification"] == "not_checkable"
    source = result["sources"]["A"]
    assert source["source_trust"] == "untrusted"
    assert source["source_review_required"] is True


def test_untrusted_source_exact_match_is_observation_not_actionable(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(
        root,
        _problem([_event("2026-09-12", "10:00", "12:00")], status="untrusted"),
    )

    row = _tournament_row(result, "t1")
    # The apparently exact match stays visible but is not an actionable
    # proposal and cannot become a positive classification.
    assert row["classification"] == "not_checkable"
    assert row["calendar_source_checkable"] is False
    candidate = row["candidates"][0]
    assert candidate["source_trusted"] is False
    assert candidate["actionable"] is False


def test_arena_mismatch_is_preserved_as_counterevidence(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", arena="Arena A")])
    result = _assess(
        root,
        _problem([_event("2026-09-12", "10:00", "12:00", arena="Arena B")]),
    )

    row = _tournament_row(result, "t1")
    assert row["classification"] == "ambiguous"
    candidate = row["candidates"][0]
    assert candidate["arena_mismatch"] is True
    assert candidate["actionable"] is False
    assert "event_arena_differs_from_canonical" in candidate["counterevidence"]


def test_age_group_conflict_blocks_positive_proposal(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(
        root,
        _problem([_event("2026-09-12", "10:00", "12:00", title="Miniputt U12")]),
    )

    row = _tournament_row(result, "t1")
    assert row["classification"] == "ambiguous"
    assert row["candidates"][0]["actionable"] is False


def test_exact_match_with_conflicting_neighbor_stays_proposed_unchanged(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(
        root,
        _problem(
            [
                _event("2026-09-12", "10:00", "12:00", title="Miniputt U10"),
                _event("2026-09-12", "13:00", "14:00", title="Miniputt U12"),
            ]
        ),
    )

    row = _tournament_row(result, "t1")
    # The exact U10 match is not obscured by the unrelated U12 observation.
    assert row["classification"] == "proposed_unchanged"
    assert row["candidate_count"] == 2
    conflicting = next(c for c in row["candidates"] if c["age_group_conflict"])
    assert conflicting["actionable"] is False
    # The observation is still visible on the event crosswalk.
    conflicting_event = next(r for r in result["events"] if r["title"] == "Miniputt U12")
    assert conflicting_event["candidate_tournaments"][0]["actionable"] is False


def test_exact_match_with_arena_conflict_neighbor_stays_proposed_unchanged(tmp_path):
    root = _promote(
        tmp_path, [_tournament("t1", date_str="2026-09-12", arena="Arena A")]
    )
    result = _assess(
        root,
        _problem(
            [
                _event("2026-09-12", "10:00", "12:00"),
                _event("2026-09-12", "13:00", "14:00", arena="Arena B"),
            ]
        ),
    )

    row = _tournament_row(result, "t1")
    assert row["classification"] == "proposed_unchanged"
    assert row["candidate_count"] == 2
    conflicting = next(c for c in row["candidates"] if c["arena_mismatch"])
    assert conflicting["actionable"] is False


def test_authority_is_reported_separately_from_source_checkability(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    known_problem = _problem([_event("2026-09-12", "10:00", "12:00")])
    event_fp = _assess(root, known_problem)["events"][0]["event_fingerprint"]
    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fp,
        tournament_id="t1",
        actor="booker",
        note="matched booking",
        problem=known_problem,
    )

    row = _tournament_row(
        _assess(root, _problem([_event("2026-09-12", "10:00", "12:00")], status="untrusted")),
        "t1",
    )
    assert row["classification"] == "associated"
    assert row["authority"] == "calendar_event_association"
    assert row["calendar_source_checkable"] is False


def test_date_window_days_does_not_bound_candidate_search(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-09-15", "10:00", "12:00")])
    from tournament_scheduler.booking.calendar_bookings import booking_assessment
    from tournament_scheduler.application.canonical_season.store_facade import load_schedule

    plan = load_schedule("2026-2027", root=root)["plan"]
    decisions = load_decisions("2026-2027", root=root)
    narrow = booking_assessment(
        problem=problem,
        plan=plan,
        decisions=decisions,
        canonical_state_revision="rev",
        season="2026-2027",
        date_window_days=1,
    )
    # The candidate is kept at any window; the window only gates absence claims.
    assert narrow["tournaments"][0]["classification"] == "proposed_changed_slot"
    assert narrow["tournaments"][0]["candidates"][0]["date_delta_days"] == 3


def test_wrong_age_title_is_visible_counterevidence(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(root, _problem([_event("2026-09-12", "10:00", "12:00", title="Miniputt U12")]))

    candidate = _tournament_row(result, "t1")["candidates"][0]
    assert candidate["age_group_conflict"] is True
    assert "event_title_age_group_differs" in candidate["counterevidence"]


def test_explicit_association_and_manual_assertion_are_reported_as_authority(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-09-12", "10:00", "12:00")])
    event_fp = _assess(root, problem)["events"][0]["event_fingerprint"]

    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fp,
        tournament_id="t1",
        actor="booker",
        note="matched booking",
        problem=problem,
    )
    associated = _tournament_row(_assess(root, problem), "t1")
    assert associated["classification"] == "associated"
    assert associated["associated_event_fingerprint"] == event_fp
    assert associated["proposal_is_binding"] is False

    set_manual_booking_assertion(
        season="2026-2027",
        root=root,
        tournament_id="t1",
        booking_status="not-booked",
        actor="booker",
        reference="email:1",
        problem=problem,
    )
    manual = _tournament_row(_assess(root, problem), "t1")
    assert manual["classification"] == "manually_asserted"
    assert manual["manual_authority"] == "manual_club_confirmation"


def test_manual_authority_keeps_advisory_provenance_without_demotion(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="10:00")])
    problem = _problem([_event("2026-09-12", "13:00", "15:00")], complete=True)
    set_manual_booking_assertion(
        season="2026-2027",
        root=root,
        tournament_id="t1",
        booking_status="booked",
        actor="booker",
        reference="email:1",
        problem=problem,
    )

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "t1")

    assert status_row["status"] == "manually_booked"
    assert status_row["operational_state"] == "booked"
    # A contradicting scrape stays visible as advisory provenance next to the
    # manual authority; it must never demote the accepted confirmation.
    assert status_row["booking_assessment_classification"] == "manually_asserted"
    assert status_row["canonical_interval"]["start_time"] == "10:00"
    assert status_row["latest_observed_interval"]["start"] == "13:00"


def test_stale_association_is_surfaced_by_assessment(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-09-12", "10:00", "12:00")])
    event_fp = _assess(root, problem)["events"][0]["event_fingerprint"]
    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fp,
        tournament_id="t1",
        actor="booker",
        note="matched booking",
        problem=problem,
    )

    schedule_path = root / "2026-2027" / "schedule.json"
    saved = json.loads(schedule_path.read_text(encoding="utf-8"))
    saved["plan"]["tournaments"][0]["date"] = "2026-09-19"
    schedule_path.write_text(json.dumps(saved), encoding="utf-8")

    result = _assess(root, problem)
    assert result["counts"]["stale_associations"] == 1
    assert _tournament_row(result, "t1")["classification"] != "associated"


def test_assessment_fingerprint_is_deterministic_and_revision_bound(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-09-13", "10:00", "12:00")])

    first = _assess(root, problem)
    second = _assess(root, problem)
    assert first["assessment_fingerprint"] == second["assessment_fingerprint"]
    assert first["canonical_state_revision"] == second["canonical_state_revision"]

    plan = load_schedule("2026-2027", root=root)["plan"]
    decisions = load_decisions("2026-2027", root=root)
    other_revision = booking_assessment(
        problem=problem,
        plan=plan,
        decisions=decisions,
        canonical_state_revision="different-revision",
        season="2026-2027",
    )
    assert other_revision["assessment_fingerprint"] != first["assessment_fingerprint"]


def test_assessment_is_read_only(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    schedule_path = root / "2026-2027" / "schedule.json"
    decisions_path = root / "2026-2027" / "decisions.json"
    before_schedule = schedule_path.read_text(encoding="utf-8")
    before_decisions = decisions_path.read_text(encoding="utf-8")

    _assess(root, _problem([_event("2026-09-12", "10:00", "12:00")]))

    assert schedule_path.read_text(encoding="utf-8") == before_schedule
    assert decisions_path.read_text(encoding="utf-8") == before_decisions


def test_booking_assessment_cli_is_read_only_and_structured(tmp_path, capsys):
    from tournament_scheduler.booking.assessment_export import BOOKING_RECONCILIATION_EXPORT_SCHEMA_VERSION
    from tournament_scheduler.cli.rvv_cli import main

    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    assert (
        main(
            [
                "season",
                "booking-assessment",
                "--season",
                "2026-2027",
                "--root",
                str(root),
                "--as-of",
                "2026-09-01",
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["canonical_state_revision"]
    assert payload["counts"]["unresolved_tournaments"] == 1
    # Each event is listed once, not repeated for every tournament of its club.
    assert payload["schema_version"] == BOOKING_RECONCILIATION_EXPORT_SCHEMA_VERSION
    assert load_decisions("2026-2027", root=root)["decisions"]["t1"]["status"] == "pending_review"


def test_source_review_required_partial_event_is_positive_candidate_not_negative_evidence(tmp_path):
    """Partial navigation blocks absence claims but not authentic observed events."""
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(
        root,
        _problem(
            [_event("2026-09-12", "10:00", "12:00")],
            status="source_review_required",
            integrity="partial",
        ),
    )

    row = _tournament_row(result, "t1")
    assert row["classification"] == "proposed_unchanged"
    assert row["calendar_source_checkable"] is False
    assert row["source_positive_evidence_usable"] is True
    assert row["evidence_reason"] == "event_evidence_usable"
    assert row["candidates"][0]["actionable"] is True
    source = result["sources"]["A"]
    assert source["source_trust"] == "source_review_required"
    assert source["source_review_required"] is True
    assert source["trusted_for_negative_claim"] is False
    assert source["event_evidence_usable"] is True


def test_source_review_required_partial_without_matching_event_stays_unresolved(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    result = _assess(
        root,
        _problem(
            [_event("2026-09-20", "10:00", "12:00", title="Miniputt U12")],
            status="source_review_required",
            integrity="partial",
        ),
    )

    row = _tournament_row(result, "t1")
    assert row["classification"] == "unmatched"
    assert row["evidence_reason"] == "source_coverage_unproven"
    assert "negative_evidence" not in row
    assert result["sources"]["A"]["trusted_for_negative_claim"] is False


def test_source_integrity_and_coverage_are_reported_per_club(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem([_event("2026-09-12", "10:00", "12:00")])
    problem["club_source_integrity"] = {"A": "suspicious"}
    problem["club_source_integrity_details"] = {
        "A": {
            "fingerprint": "fp1",
            "requested_start": "2026-09-01",
            "requested_end": "2027-03-28",
            "observed_start": "2026-09-01",
            "observed_end": "2027-03-06",
            "event_observed_start": "2026-10-01",
            "event_observed_end": "2027-03-06",
            "event_count": 171,
        }
    }
    problem["club_coverage_proven"] = {"A": False}

    source = _assess(root, problem)["sources"]["A"]

    assert source["source_integrity"] == "suspicious"
    assert source["source_integrity_fingerprint"] == "fp1"
    assert source["requested_window"] == {"start": "2026-09-01", "end": "2027-03-28"}
    assert source["observed_window"] == {"start": "2026-09-01", "end": "2027-03-06"}
    assert source["event_observed_window"] == {"start": "2026-10-01", "end": "2027-03-06"}
    assert source["source_event_count"] == 171
    assert source["coverage_proven"] is False


def _fabricated_placeholder_intervals(count=25):
    """A club whose whole calendar was defaulted to 00:00/1h by a scraper.

    Mirrors the raw Stage 2 fingerprint (identical duration + literal midnight)
    in the normalized interval form that the assessment actually consumes.
    """
    return [
        _event(f"2026-09-{day:02d}", "00:00", "01:00", title=f"Jutul U{day % 8}")
        for day in range(1, count + 1)
    ]


def test_fabricated_placeholder_intervals_fail_closed_despite_known_status(tmp_path):
    """Regression guard for the Jutul StyledCalendar placeholder bug.

    The stored per-club status can say ``known`` (evidence baked before the
    raw-event fingerprint detector existed), but the assessment must
    independently refuse to render the fabricated 00:00/1h intervals as a
    credible booking proposal.
    """
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem(_fabricated_placeholder_intervals(), status="known")

    result = _assess(root, problem)

    row = _tournament_row(result, "t1")
    assert row["classification"] == "not_checkable"
    assert row["calendar_source_checkable"] is False
    source = result["sources"]["A"]
    assert source["source_trust"] == "source_review_required"
    assert source["source_review_required"] is True
    assert source["fabricated_placeholder_signal"] is not None
    # Every observation stays visible for debugging but is never actionable.
    assert row["candidates"]
    assert all(candidate["source_trusted"] is False for candidate in row["candidates"])
    assert all(candidate["actionable"] is False for candidate in row["candidates"])


def test_varied_intervals_keep_known_source_trusted(tmp_path):
    """The new guard must not over-flag a genuinely varied calendar."""
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    intervals = [
        _event(f"2026-09-{day:02d}", f"{10 + (day % 8):02d}:00", f"{12 + (day % 8):02d}:00")
        for day in range(1, 26)
    ]
    result = _assess(root, _problem(intervals, status="known"))

    source = result["sources"]["A"]
    assert source["source_trust"] == "trusted"
    assert source["fabricated_placeholder_signal"] is None


def test_malformed_interval_evidence_fails_closed_without_crashing(tmp_path):
    """Structurally unusable interval evidence must not crash the report nor be
    silently treated as a trustworthy ``known`` calendar."""
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    problem = _problem(42, status="known")  # non-iterable club_busy_intervals["A"]

    result = _assess(root, problem)

    row = _tournament_row(result, "t1")
    assert row["classification"] == "not_checkable"
    source = result["sources"]["A"]
    assert source["source_trust"] == "source_review_required"
    assert source["fabricated_placeholder_signal"] is not None


def test_unparseable_interval_evidence_fails_closed(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12")])
    malformed = [
        {"date": f"2026-09-{day:02d}", "start": None, "end": None}
        for day in range(1, 26)
    ]
    result = _assess(root, _problem(malformed, status="known"))

    assert _tournament_row(result, "t1")["classification"] == "not_checkable"
    assert result["sources"]["A"]["fabricated_placeholder_signal"] is not None


def test_booking_status_interval_comparison_reports_exact_plan_vs_calendar_deltas(tmp_path):
    """Plan-vs-calendar comparison carries exact minute deltas (issue #719)."""

    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [_event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen")],
        complete=True,
    )

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "asker-u10")
    comparison = status_row["interval_comparison"]

    assert comparison["status"] == "differs"
    assert comparison["effective_canonical"] == {
        "date": "2026-09-12",
        "start": "10:00",
        "end": status_row["canonical_interval"]["end_time"],
    }
    assert comparison["observed"] == {"date": "2026-09-12", "start": "13:00", "end": "15:00"}
    assert comparison["same_date"] is True
    assert comparison["start_delta_minutes"] == 180
    assert comparison["end_delta_minutes"] == 15 * 60 - int(comparison["effective_canonical"]["end"][:2]) * 60 - int(
        comparison["effective_canonical"]["end"][3:]
    )


def test_booking_status_interval_comparison_labels_canonical_interval_as_effective_not_planned(tmp_path):
    """The canonical interval is the effective baseline, never a competing "plan" (issue #869)."""

    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [_event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen")],
        complete=True,
    )

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=problem), "asker-u10")
    comparison = status_row["interval_comparison"]

    assert "planned" not in comparison
    assert comparison["effective_canonical"] == {
        "date": status_row["canonical_interval"]["date"],
        "start": status_row["canonical_interval"]["start_time"],
        "end": status_row["canonical_interval"]["end_time"],
    }


def test_booking_status_interval_comparison_without_observation_is_not_a_match(tmp_path):
    root = _promote(tmp_path, [_tournament("t1", date_str="2026-09-12", start="10:00", host="A")])

    status_row = _tournament_row(booking_status_report(season="2026-2027", root=root, problem=_problem([])), "t1")

    assert status_row["interval_comparison"]["status"] == "no_observed_interval"
    assert status_row["interval_comparison"]["observed"] is None
    assert status_row["interval_comparison"]["start_delta_minutes"] is None


def test_host_club_text_view_shows_plan_and_calendar_intervals(tmp_path, capsys):
    from tournament_scheduler.cli.booking_status_text import format_host_club_booking_status
    from tournament_scheduler.cli.rvv_cli import main

    root = _promote(
        tmp_path,
        [
            _tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A"),
            _tournament("other", date_str="2026-09-13", start="10:00", host="B", teams=_teams(("B", "C", "D", "A"))),
        ],
    )
    problem = _problem(
        [_event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen")],
        complete=True,
    )

    report = booking_status_report(season="2026-2027", root=root, problem=problem, host_club="A")
    text = format_host_club_booking_status(report)

    assert "host club A (2026-2027)" in text
    assert "asker-u10" in text
    assert "other" not in text
    assert "| calendar 2026-09-12 13:00-15:00 | differs: start +180 min" in text

    assert main(
        [
            "season", "booking-status",
            "--season", "2026-2027",
            "--root", str(root),
            "--host-club", "A",
        ]
    ) == 0
    # The CLI resolves its problem from stored state, which carries no calendar
    # events, so the observation is honestly reported as absent.
    cli_text = capsys.readouterr().out
    assert cli_text.startswith("Booking status for host club A")
    assert "calendar: no matched observation" in cli_text
    assert "asker-u10" in cli_text
    assert "other" not in cli_text

    assert main(
        [
            "season", "booking-status",
            "--season", "2026-2027",
            "--root", str(root),
            "--host-club", "A",
            "--json",
        ]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tournaments"][0]["interval_comparison"]["status"] == "no_observed_interval"


def test_interval_comparison_reports_date_shift_as_exact_minutes():
    """A proximate-date shift is a real distance, not a clock-time difference (PR #776 review)."""

    from tournament_scheduler.booking.status_crosswalk import interval_comparison

    planned = {"date": "2026-09-12", "start_time": "10:00", "end_time": "12:00"}
    next_day = {"date": "2026-09-13", "start": "10:00", "end": "12:00"}
    comparison = interval_comparison(planned, next_day)

    assert comparison["status"] == "differs"
    assert comparison["same_date"] is False
    assert comparison["start_delta_minutes"] == 24 * 60
    assert comparison["end_delta_minutes"] == 24 * 60

    earlier_and_shifted = interval_comparison(planned, {"date": "2026-09-11", "start": "09:30", "end": "11:00"})
    assert earlier_and_shifted["start_delta_minutes"] == -(24 * 60) - 30
    assert earlier_and_shifted["end_delta_minutes"] == -(24 * 60) - 60

    assert interval_comparison(planned, {"date": "not-a-date", "start": "10:00", "end": "12:00"})["status"] == "not_comparable"


def test_host_club_view_lists_calendar_events_no_tournament_claims(tmp_path):
    """Calendar events of the host club without a clear tournament match are shown (issue #719)."""
    from tournament_scheduler.cli.booking_status_text import format_host_club_booking_status

    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [
            _event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen"),
            _event("2026-09-20", "18:00", "19:00", title="Lagtrening", club="A", arena="Askerhallen"),
            _event("2026-09-21", "18:00", "19:00", title="Annet lag", club="B"),
        ],
        complete=True,
    )

    report = booking_status_report(season="2026-2027", root=root, problem=problem, host_club="A")
    unresolved = report["unresolved_calendar_events"]

    assert [(event["date"], event["title"], event["reason"]) for event in unresolved] == [
        ("2026-09-20", "Lagtrening", "unmatched"),
    ]
    assert set(unresolved[0]) == {"event_fingerprint", "date", "start", "end", "title", "availability", "reason"}
    text = format_host_club_booking_status(report)
    assert "Calendar events without one clear tournament match: 1" in text
    assert "2026-09-20 18:00-19:00 Lagtrening" in text
    assert "Annet lag" not in text

    whole_season = booking_status_report(season="2026-2027", root=root, problem=problem)
    assert "unresolved_calendar_events" not in whole_season


def test_host_club_view_lists_an_event_claimed_by_several_tournaments(tmp_path):
    root = _promote(
        tmp_path,
        [
            _tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A"),
            _tournament("asker-u12", date_str="2026-09-13", start="10:30", arena="Askerhallen", host="A"),
        ],
    )
    problem = _problem(
        [_event("2026-09-12", "10:00", "12:00", title="Felles hall", arena="Askerhallen")],
        complete=True,
    )

    report = booking_status_report(season="2026-2027", root=root, problem=problem, host_club="A")

    reasons = [event["reason"] for event in report["unresolved_calendar_events"] if event["title"] == "Felles hall"]
    assert reasons == ["multiple_tournaments"]


HOST_CLUB_JSON_KEYS = {
    "calendar_audit",
    "canonical_state_revision",
    "cancelled_tournaments",
    "club_booking_sources",
    "counts",
    "host_club",
    "manual_booking_queue",
    "rejected_booking_evidence",
    "season",
    "tournaments",
    "unresolved_calendar_events",
}
WHOLE_SEASON_JSON_KEYS = HOST_CLUB_JSON_KEYS - {"host_club", "unresolved_calendar_events"}
HOST_CLUB_ROW_KEYS = {"tournament_id", "date", "age_group", "arena", "canonical_interval", "latest_observed_interval", "interval_comparison", "operational_state"}


def test_host_club_booking_status_json_is_a_stable_api(tmp_path):
    """The host-scoped JSON is a documented contract, not a reconstructed layout (issue #719)."""
    root = _promote(
        tmp_path,
        [_tournament("asker-u10", date_str="2026-09-12", start="10:00", arena="Askerhallen", host="A")],
    )
    problem = _problem(
        [_event("2026-09-12", "13:00", "15:00", title="Miniputt U10", arena="Askerhallen")],
        complete=True,
    )

    scoped = booking_status_report(season="2026-2027", root=root, problem=problem, host_club="A")
    whole = booking_status_report(season="2026-2027", root=root, problem=problem)

    assert set(scoped) == HOST_CLUB_JSON_KEYS
    assert set(whole) == WHOLE_SEASON_JSON_KEYS
    assert HOST_CLUB_ROW_KEYS <= set(scoped["tournaments"][0])
    assert scoped["host_club"] == "A"
