"""Atomic scoped batch maintenance for simultaneous request-constraint violations.

These are generic regressions: they build a small canonical season where two
independent ``team_unavailable`` constraints invalidate two different
tournaments, prove no single canonical mutation can make progress, and prove an
explicitly scoped in-memory batch repairs the whole set in one atomic commit
while an unaffected tournament stays byte-for-byte unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.calendar_coverage import known_calendars
from tournament_scheduler.booking.calendar_bookings import (
    active_manual_assertions,
    manual_assertion_records,
    release_booking_authority_for_new_cancellations,
)
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.application.canonical_season.store_facade import (
    SeasonStateError,
    add_request_constraint,
    approve_tournament,
    batch_maintenance,
    booking_status_report,
    load_decisions,
    load_schedule,
    move_tournament,
    promote_from_stage3,
    request_constraint_report,
    set_manual_booking_assertion,
    swap_participants,
)
from tournament_scheduler.application.canonical_season.batch import batch_maintenance as batch_service
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.testing.reviewed_export import (
    build_problem_from_candidate,
    write_reviewed_stage4_export,
)


def _round_robin_games(labels: list[str]) -> list[dict]:
    pairs = [
        (labels[0], labels[1]),
        (labels[2], labels[3]),
        (labels[0], labels[2]),
        (labels[1], labels[3]),
        (labels[0], labels[3]),
        (labels[1], labels[2]),
    ]
    return [
        {
            "home": home,
            "away": away,
            "parallel_slot": index % 2,
            "round_number": index // 2 + 1,
        }
        for index, (home, away) in enumerate(pairs)
    ]


def _tournament(
    tournament_id: str,
    date: str,
    host_club: str,
    arena: str,
    teams: list[tuple[str, str]],
    start_time: str,
) -> dict:
    roster = [{"club": club, "label": label, "age_group": "U10"} for club, label in teams]
    return {
        "id": tournament_id,
        "date": date,
        "arena": arena,
        "age_group": "U10",
        "host_club": host_club,
        "start_time": start_time,
        "teams": roster,
        "games": _round_robin_games([label for _club, label in teams]),
    }


def _candidate() -> dict:
    return {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [
            _tournament(
                "u10-a-20260912",
                "2026-09-12",
                "Kongsberg",
                "Arena A",
                [("Kongsberg", "K1"), ("X", "X1"), ("Y", "Y1"), ("Z", "Z1")],
                "10:00",
            ),
            _tournament(
                "u10-b-20260920",
                "2026-09-20",
                "X",
                "Arena B",
                [("Kongsberg", "K1"), ("X", "X1"), ("W", "W1"), ("V", "V1")],
                "12:00",
            ),
            _tournament(
                "u10-c-20261018",
                "2026-10-18",
                "C",
                "Arena C",
                [("C", "C1"), ("C", "C2"), ("D", "D1"), ("D", "D2")],
                "14:00",
            ),
        ],
    }


def _stage_plan(
    state: PipelineState,
    candidate: dict | None = None,
    problem: dict | None = None,
) -> None:
    state.write_stage(
        StageName.PLANNING,
        {"plan": candidate or _candidate()},
        status=StageStatus.DONE,
    )
    write_reviewed_stage4_export(state, problem=problem)


def _promote(
    tmp_path: Path,
    *,
    candidate: dict | None = None,
    problem: dict | None = None,
) -> tuple[Path, Path]:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, candidate, problem)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    return work_dir, root


def _add_unavailable(
    root: Path,
    request_id: str,
    date: str,
    *,
    club: str = "Kongsberg",
    label: str = "K1",
) -> None:
    add_request_constraint(
        season="2026-2027",
        type="team_unavailable",
        request_id=request_id,
        teams=[{"club": club, "label": label, "age_group": "U10"}],
        date_from=date,
        root=root,
        actor="tester",
    )


def _schedule_bytes(root: Path) -> bytes:
    return (root / "2026-2027" / "schedule.json").read_bytes()


def _decisions_bytes(root: Path) -> bytes:
    return (root / "2026-2027" / "decisions.json").read_bytes()


def _booked_row(root: Path, tournament_id: str) -> dict:
    report = booking_status_report(season="2026-2027", root=root)
    return next(row for row in report["tournaments"] if row["tournament_id"] == tournament_id)


def _tournaments_by_id(root: Path) -> dict[str, dict]:
    schedule = load_schedule("2026-2027", root=root)
    return {tournament["id"]: tournament for tournament in schedule["plan"]["tournaments"]}


def test_individual_moves_resolve_preexisting_violations_independently(
    tmp_path: Path,
) -> None:
    """A pre-existing violation no longer deadlocks an unrelated single mutation."""
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")
    _add_unavailable(root, "winter-B", "2026-09-20")
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 2

    # Moving A resolves A's own constraint. B's unchanged baseline violation is
    # visible debt and does not veto the unrelated move.
    moved_a = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        request_id="winter-repair-a",
    )
    assert moved_a["plan"]
    assert _tournaments_by_id(root)["u10-a-20260912"]["date"] == "2026-09-13"
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 1

    # Repairing B then clears the remaining debt.
    moved_b = move_tournament(
        season="2026-2027",
        tournament_id="u10-b-20260920",
        root=root,
        date="2026-09-21",
        request_id="winter-repair-b",
    )
    assert moved_b["plan"]
    assert _tournaments_by_id(root)["u10-b-20260920"]["date"] == "2026-09-21"
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 0

    decisions = load_decisions("2026-2027", root=root)
    moves = [
        event
        for event in decisions.get("history", [])
        if event.get("event") == "move"
    ]
    assert len(moves) == 2


def test_batch_partial_repair_keeps_unrelated_preexisting_violation(
    tmp_path: Path,
) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")
    _add_unavailable(root, "winter-B", "2026-09-20")

    result = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-09-13"}
        ],
        scope=["u10-a-20260912"],
        request_id="partial-repair",
        actor="tester",
    )
    assert result["committed"] is True
    assert result["refused"] is False
    assert result["request_constraint_regressions"] == []
    # B's unchanged violation stays visible as unresolved debt.
    assert result["remaining_request_constraint_violations"]
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 1


def test_batch_operation_outside_declared_scope_is_refused(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    with pytest.raises(SeasonStateError, match="outside the declared scope"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-c-20261018", "date": "2026-10-25"}
            ],
            scope=["u10-a-20260912", "u10-b-20260920"],
            request_id="out-of-scope",
            actor="tester",
        )
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_lock_conflict_refuses_without_partial_write(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")
    _add_unavailable(root, "winter-B", "2026-09-20")
    approve_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        actor="booker",
        note="ice booked",
    )
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    with pytest.raises(SeasonStateError, match="approval/lock"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-09-13"},
                {"op": "move", "tournament_id": "u10-b-20260920", "date": "2026-09-21"},
            ],
            scope=["u10-a-20260912", "u10-b-20260920"],
            request_id="locked-batch",
            actor="tester",
        )
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_protection_conflict_refuses_without_partial_write(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    accepted = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-10-03"}
        ],
        scope=["u10-a-20260912"],
        request_id="accepted-move",
        actor="tester",
    )
    assert accepted["committed"] is True
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    with pytest.raises(SeasonStateError, match="accepted change protection"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-10-10"}
            ],
            scope=["u10-a-20260912"],
            request_id="undo-move",
            actor="tester",
        )
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions
    assert _tournaments_by_id(root)["u10-a-20260912"]["date"] == "2026-10-03"


def test_batch_hard_verification_failure_refuses_without_partial_write(
    tmp_path: Path,
) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-X", "2026-09-12", club="X", label="X1")
    _add_unavailable(root, "winter-W", "2026-09-20", club="W", label="W1")
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    with pytest.raises(SeasonStateError, match="hard verification"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-10-25"},
                {"op": "move", "tournament_id": "u10-b-20260920", "date": "2026-10-25"},
            ],
            scope=["u10-a-20260912", "u10-b-20260920"],
            request_id="hard-failure",
            actor="tester",
        )
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_operational_acceptability_regression_refuses(tmp_path: Path) -> None:
    candidate = _candidate()
    problem = build_problem_from_candidate(candidate)
    problem["ice_time_minutes"] = {"U10": 120}
    problem["round_length_minutes"] = {"U10": 30}
    problem.update(known_calendars(["Kongsberg"]))
    problem["club_busy_intervals"] = {
        "Kongsberg": [{"date": "2026-10-25", "start": "00:00", "end": "23:59"}]
    }
    _work_dir, root = _promote(tmp_path, candidate=candidate, problem=problem)
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    with pytest.raises(SeasonStateError, match="operational placement work"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-10-25"}
            ],
            scope=["u10-a-20260912"],
            request_id="manual-placement",
            actor="tester",
        )
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_composes_participant_swap_and_move(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12", club="Y", label="Y1")
    _add_unavailable(root, "winter-B", "2026-09-20")

    result = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {
                "op": "swap_participants",
                "tournament_a": "u10-a-20260912",
                "team_a": "Y1",
                "tournament_b": "u10-b-20260920",
                "team_b": "W1",
            },
            {"op": "move", "tournament_id": "u10-b-20260920", "date": "2026-09-21"},
        ],
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="swap-and-move",
        actor="tester",
    )
    assert result["committed"] is True
    assert result["remaining_request_constraint_violations"] == []
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 0

    by_id = _tournaments_by_id(root)
    assert {team["label"] for team in by_id["u10-a-20260912"]["teams"]} == {
        "K1",
        "X1",
        "W1",
        "Z1",
    }
    assert {team["label"] for team in by_id["u10-b-20260920"]["teams"]} == {
        "K1",
        "X1",
        "Y1",
        "V1",
    }
    assert by_id["u10-b-20260920"]["date"] == "2026-09-21"
    assert result["team_consequences"]
    assert result["consequence_acceptable"] is True


def test_existing_single_operations_ignore_unchanged_preexisting_violation(
    tmp_path: Path,
) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")

    # The baseline violation is on u10-a's K1; moving an unrelated tournament
    # and swapping unrelated participants are both accepted and leave it visible.
    move_tournament(
        season="2026-2027",
        tournament_id="u10-b-20260920",
        root=root,
        date="2026-09-21",
    )
    swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="Y1",
        tournament_b_id="u10-b-20260920",
        team_b_label="W1",
        root=root,
    )
    assert request_constraint_report("2026-2027", root=root)["unsatisfied_count"] == 1


def test_batch_dry_run_reports_without_writing(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")
    _add_unavailable(root, "winter-B", "2026-09-20")
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-09-13"},
            {"op": "move", "tournament_id": "u10-b-20260920", "date": "2026-09-21"},
        ],
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="dry-run",
        actor="tester",
        dry_run=True,
    )
    assert preview["dry_run"] is True
    assert preview["committed"] is False
    assert preview["refused"] is False
    assert preview["declared_scope"] == ["u10-a-20260912", "u10-b-20260920"]
    assert preview["changed_tournament_ids"] == ["u10-a-20260912", "u10-b-20260920"]
    assert preview["changed_outside_scope"] == []
    assert preview["remaining_request_constraint_violations"] == []
    assert preview["hard_verification_ok"] is True
    assert preview["operational_acceptable"] is True
    assert preview["candidate_schedule_revision"] != preview["before_schedule_revision"]
    assert preview["candidate_canonical_revision"] != preview["before_canonical_revision"]
    assert preview["verdict"]["applicable"] is True
    assert preview["verdict"]["status"] == "safe_to_apply"
    assert all(preview["verdict"]["checks"].values())
    assert preview["verdict"]["blockers"] == []
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_dry_run_reports_unrelated_preexisting_violation(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    _add_unavailable(root, "winter-A", "2026-09-12")
    _add_unavailable(root, "winter-B", "2026-09-20")
    before_schedule = _schedule_bytes(root)
    before_decisions = _decisions_bytes(root)

    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-09-13"}
        ],
        scope=["u10-a-20260912"],
        request_id="dry-run-partial",
        actor="tester",
        dry_run=True,
    )
    assert preview["committed"] is False
    assert preview["refused"] is False
    assert preview["request_constraint_regressions"] == []
    # B's unchanged violation is reported as remaining debt, not as a refusal.
    assert preview["remaining_request_constraint_violations"]
    assert preview["request_constraint_acceptable"] is True
    assert _schedule_bytes(root) == before_schedule
    assert _decisions_bytes(root) == before_decisions


def test_batch_cancellation_is_a_supported_operation(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    before = (_schedule_bytes(root), _decisions_bytes(root))
    operations = [
        {"op": "cancel", "tournament_id": "u10-c-20261018", "reason": "ice unavailable"}
    ]

    # A cancellation removes one appearance from every remaining participant,
    # so the participation and temporal consequences must be accepted
    # explicitly and per team; a bare cancel is refused and writes nothing.
    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-c-20261018"],
        request_id="cancel-c",
        actor="tester",
        dry_run=True,
    )
    assert preview["refused"] is True
    assert preview["verdict"]["applicable"] is False
    assert preview["verdict"]["status"] == "blocked"
    assert preview["verdict"]["blockers"] == preview["refusal_reasons"]
    assert preview["consequence_acceptable"] is False
    assert {
        (item["team"], item["code"])
        for item in preview["regression_acceptance"]["unaccepted_regressions"]
    } == {
        (team, code)
        for team in ("C1", "C2", "D1", "D2")
        for code in ("participation_count_changed", "temporal_coverage_materially_worse")
    }
    with pytest.raises(SeasonStateError, match="materially worsens"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=operations,
            scope=["u10-c-20261018"],
            request_id="cancel-c",
            actor="tester",
        )
    assert (_schedule_bytes(root), _decisions_bytes(root)) == before

    result = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-c-20261018"],
        request_id="cancel-c",
        actor="tester",
        accept_regressions=[
            f"{club}|{team}|U10={code}"
            for club, team in (("C", "C1"), ("C", "C2"), ("D", "D1"), ("D", "D2"))
            for code in ("participation_count_changed", "temporal_coverage_materially_worse")
        ],
        accept_regression_reason="ice unavailable; all four U10 teams accept one fewer appearance",
    )
    assert result["committed"] is True
    by_id = _tournaments_by_id(root)
    assert by_id["u10-c-20261018"]["cancelled"] is True
    assert by_id["u10-c-20261018"]["cancellation_reason"] == "ice unavailable"


def test_cancellation_releases_booked_assertion_but_keeps_its_provenance(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    for tournament_id, reference in (
        ("u10-c-20261018", "email:c-confirmation"),
        ("u10-a-20260912", "email:a-confirmation"),
    ):
        set_manual_booking_assertion(
            season="2026-2027",
            root=root,
            tournament_id=tournament_id,
            booking_status="booked",
            actor="booker",
            note="club confirmed booking",
            reference=reference,
        )
    assert _booked_row(root, "u10-c-20261018")["status"] == "manually_booked"

    result = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[{"op": "cancel", "tournament_id": "u10-c-20261018", "reason": "ice unavailable"}],
        scope=["u10-c-20261018"],
        request_id="cancel-c-booked",
        actor="tester",
        accept_regressions=[
            f"{club}|{team}|U10={code}"
            for club, team in (("C", "C1"), ("C", "C2"), ("D", "D1"), ("D", "D2"))
            for code in ("participation_count_changed", "temporal_coverage_materially_worse")
        ],
        accept_regression_reason="ice unavailable; all four U10 teams accept one fewer appearance",
    )
    assert result["committed"] is True

    decisions = json.loads(_decisions_bytes(root))
    records = {record["tournament_id"]: record for record in manual_assertion_records(decisions)}
    released = records["u10-c-20261018"]
    # Historical evidence stays inspectable with its provenance and the reason
    # the booking authority ended; it is no longer an active assertion.
    assert released["status"] == "superseded"
    assert released["supersede_reason"] == "tournament_cancelled"
    assert released["superseded_by_operation"] == "batch_maintenance"
    assert released["note"] == "club confirmed booking"
    assert released["reference"] == "email:c-confirmation"
    # Only the cancelled tournament is affected.
    assert records["u10-a-20260912"]["status"] == "active"
    assert [record["tournament_id"] for record in active_manual_assertions(decisions)] == [
        "u10-a-20260912"
    ]
    # The cancelled tournament is no longer an active booking row; its history
    # is reported under cancelled_tournaments (#842).
    report = booking_status_report(season="2026-2027", root=root)
    assert "u10-c-20261018" not in {row["tournament_id"] for row in report["tournaments"]}
    assert [row["tournament_id"] for row in report["cancelled_tournaments"]] == ["u10-c-20261018"]
    assert _booked_row(root, "u10-a-20260912")["status"] == "manually_booked"


def test_release_of_new_cancellation_is_pure_and_idempotent() -> None:
    decisions = {
        "manual_booking_assertions": [
            {"id": "m1", "tournament_id": "t1", "status": "active", "note": "booked"},
            {"id": "m2", "tournament_id": "t2", "status": "active", "note": "booked"},
        ],
        "calendar_booking_associations": [
            {"id": "c1", "tournament_id": "t1", "status": "active", "event_fingerprint": "e1"},
            {"id": "c2", "tournament_id": "t2", "event_fingerprint": "e2"},
        ],
    }
    before = {"tournaments": [{"id": "t1"}, {"id": "t2"}]}
    after = {"tournaments": [{"id": "t1", "cancelled": True}, {"id": "t2"}]}
    snapshot = json.loads(json.dumps(decisions))

    released = release_booking_authority_for_new_cancellations(
        decisions, before_plan=before, after_plan=after, now="2026-10-16T10:00:00+00:00", operation="team_retirement"
    )
    # The input is never mutated, so a refused candidate writes nothing.
    assert decisions == snapshot
    manual = released["manual_booking_assertions"]
    assert [record["status"] for record in manual] == ["superseded", "active"]
    assert manual[0]["supersede_reason"] == "tournament_cancelled"
    assert manual[0]["superseded_by_operation"] == "team_retirement"
    # Historical evidence stays in place; the raw event link is released, not deleted.
    association = released["calendar_booking_associations"][0]
    assert association["status"] == "superseded"
    assert association["event_fingerprint"] == "e1"
    assert released["calendar_booking_associations"][1].get("status") is None

    # Replaying the same cancellation finds nothing left to release.
    replayed = release_booking_authority_for_new_cancellations(
        released, before_plan=before, after_plan=after, now="2026-10-17T10:00:00+00:00", operation="team_retirement"
    )
    assert replayed == released
    assert replayed["manual_booking_assertions"][0]["superseded_at"] == "2026-10-16T10:00:00+00:00"


def test_release_ignores_tournament_already_cancelled_before() -> None:
    decisions = {
        "manual_booking_assertions": [
            {"id": "m1", "tournament_id": "t1", "status": "active", "note": "booked"},
        ],
    }
    cancelled = {"tournaments": [{"id": "t1", "cancelled": True}]}

    released = release_booking_authority_for_new_cancellations(
        decisions, before_plan=cancelled, after_plan=cancelled, now="2026-10-16T10:00:00+00:00", operation="batch_maintenance"
    )
    assert released["manual_booking_assertions"][0]["status"] == "active"


def test_batch_rejects_unknown_scope_id(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    with pytest.raises(SeasonStateError, match="unknown tournament ids"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[
                {"op": "move", "tournament_id": "u10-a-20260912", "date": "2026-09-13"}
            ],
            scope=["u10-a-20260912", "does-not-exist"],
            request_id="unknown-scope",
            actor="tester",
        )


def test_batch_three_team_rotation_protects_only_the_net_rosters(tmp_path: Path) -> None:
    # Y1 -> B, W1 -> C, C1 -> A as two chained swaps: W1 passes through A
    # transiently, which must not leave a protection the final roster undoes.
    _work_dir, root = _promote(tmp_path)
    operations = [
        {
            "op": "swap_participants",
            "tournament_a": "u10-a-20260912",
            "team_a": "Y1",
            "tournament_b": "u10-b-20260920",
            "team_b": "W1",
        },
        {
            "op": "swap_participants",
            "tournament_a": "u10-a-20260912",
            "team_a": "W1",
            "tournament_b": "u10-c-20261018",
            "team_b": "C2",
        },
    ]
    kwargs = dict(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-a-20260912", "u10-b-20260920", "u10-c-20261018"],
        request_id="rotation",
        actor="tester",
    )
    preview = batch_maintenance(**kwargs, dry_run=True)
    protected = {
        (protection["kind"], protection["tournament_id"], protection["team"]["label"])
        for protection in preview["protections_to_add"]
    }
    assert ("must_participate", "u10-a-20260912", "W1") not in protected
    assert ("must_not_participate", "u10-c-20261018", "W1") not in protected
    assert ("must_participate", "u10-c-20261018", "W1") in protected

    # The fixture's rotation widens C2's season gap; accept exactly that so the
    # commit exercises the protection gate rather than the consequence gate.
    result = batch_maintenance(
        **kwargs,
        accept_regressions=["C2=temporal_coverage_materially_worse"],
        accept_regression_reason="test fixture trade-off",
    )
    assert result["committed"] is True
    by_id = _tournaments_by_id(root)
    assert "C2" in {team["label"] for team in by_id["u10-a-20260912"]["teams"]}
    assert "W1" in {team["label"] for team in by_id["u10-c-20261018"]["teams"]}


def test_batch_swap_and_swap_back_adds_no_roster_protection(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    swap = {
        "op": "swap_participants",
        "tournament_a": "u10-a-20260912",
        "team_a": "Y1",
        "tournament_b": "u10-b-20260920",
        "team_b": "W1",
    }
    swap_back = {**swap, "team_a": "W1", "team_b": "Y1"}
    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[swap, swap_back],
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="net-zero",
        actor="tester",
        dry_run=True,
    )
    # Roster order/games may be regenerated, but membership is unchanged, so
    # nothing may be newly protected.
    assert preview["protections_to_add"] == []



_CANCEL_C_ACCEPTANCES = [
    f"{club}|{team}|U10={code}"
    for club, team in (("C", "C1"), ("C", "C2"), ("D", "D1"), ("D", "D2"))
    for code in ("participation_count_changed", "temporal_coverage_materially_worse")
]


def _cancel_c(root: Path) -> None:
    batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[{"op": "cancel", "tournament_id": "u10-c-20261018", "reason": "lost ice"}],
        scope=["u10-c-20261018"],
        request_id="cancel-c-for-restore",
        actor="tester",
        accept_regressions=_CANCEL_C_ACCEPTANCES,
        accept_regression_reason="ice unavailable; all four U10 teams accept one fewer appearance",
    )


def test_batch_restore_reinstates_a_cancelled_tournament_in_one_atomic_batch(
    tmp_path: Path,
) -> None:
    _work_dir, root = _promote(tmp_path)
    _cancel_c(root)
    assert _tournaments_by_id(root)["u10-c-20261018"]["cancelled"] is True
    before_other = {
        tid: tournament
        for tid, tournament in _tournaments_by_id(root).items()
        if tid != "u10-c-20261018"
    }

    # Restore and adopt a different start time in the same atomic scenario.
    operations = [
        {"op": "restore", "tournament_id": "u10-c-20261018", "reason": "host calendar shows it"},
        {"op": "move", "tournament_id": "u10-c-20261018", "start_time": "16:00"},
    ]
    # Like a cancellation, a restoration changes every participant's
    # appearance count, so the change must be accepted explicitly per team.
    bare = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-c-20261018"],
        request_id="restore-c",
        actor="tester",
        dry_run=True,
    )
    assert bare["refused"] is True
    assert {
        (item["team"], item["code"])
        for item in bare["regression_acceptance"]["unaccepted_regressions"]
    } == {(team, "participation_count_changed") for team in ("C1", "C2", "D1", "D2")}

    acceptances = [
        f"{club}|{team}|U10=participation_count_changed"
        for club, team in (("C", "C1"), ("C", "C2"), ("D", "D1"), ("D", "D2"))
    ]
    reason = "host calendar confirms the tournament; teams regain the appearance"
    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-c-20261018"],
        request_id="restore-c",
        actor="tester",
        dry_run=True,
        accept_regressions=acceptances,
        accept_regression_reason=reason,
    )
    assert preview["committed"] is False
    assert preview["restorations"][0]["tournament_id"] == "u10-c-20261018"
    assert preview["restorations"][0]["previous_cancellation_reason"] == "lost ice"
    assert preview["restorations"][0]["notifications_required"]
    assert preview["verdict"]["applicable"] is True, preview["refusal_reasons"]
    assert _tournaments_by_id(root)["u10-c-20261018"]["cancelled"] is True

    result = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=operations,
        scope=["u10-c-20261018"],
        request_id="restore-c",
        actor="tester",
        accept_regressions=acceptances,
        accept_regression_reason=reason,
    )
    assert result["committed"] is True
    restored = _tournaments_by_id(root)["u10-c-20261018"]
    assert not restored.get("cancelled")
    assert "cancellation_reason" not in restored
    assert restored["start_time"] == "16:00"
    # Nothing outside the declared scope changes.
    after = _tournaments_by_id(root)
    assert {tid: t for tid, t in after.items() if tid != "u10-c-20261018"} == before_other
    # The restored tournament is an active booking row again, not cancelled history.
    report = booking_status_report(season="2026-2027", root=root)
    assert "u10-c-20261018" in {row["tournament_id"] for row in report["tournaments"]}
    assert report["cancelled_tournaments"] == []


def test_batch_restore_refuses_a_tournament_that_is_not_cancelled(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    before = (_schedule_bytes(root), _decisions_bytes(root))
    with pytest.raises(SeasonStateError, match="not cancelled"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[{"op": "restore", "tournament_id": "u10-c-20261018"}],
            scope=["u10-c-20261018"],
            request_id="restore-active",
            actor="tester",
        )
    assert (_schedule_bytes(root), _decisions_bytes(root)) == before


def test_batch_restore_must_stay_inside_the_declared_scope(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    _cancel_c(root)
    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[{"op": "restore", "tournament_id": "u10-c-20261018"}],
        scope=["u10-a-20260912"],
        request_id="restore-out-of-scope",
        actor="tester",
        dry_run=True,
    )
    assert preview["refused"] is True
    assert preview["referenced_outside_scope"] == ["u10-c-20261018"]


def test_published_history_replay_applies_a_batch_restoration() -> None:
    """A sealed season's lifecycle reconciliation must replay cancel then restore."""
    from tournament_scheduler.publication.mutation_history import replay_recorded_mutations

    seed = {
        "t1": {
            "id": "t1",
            "date": "2026-09-12",
            "start_time": "10:00",
            "duration_minutes": 120,
            "end_time": "12:00",
            "arena": "Arena A",
            "host_club": "A",
            "age_group": "U10",
            "participants": [],
        }
    }
    history = [
        {
            "event": "batch_maintenance",
            "details": {"cancellations": [{"tournament_id": "t1", "reason": "lost ice"}]},
        },
        {
            "event": "batch_maintenance",
            "details": {"restorations": [{"tournament_id": "t1", "reason": "calendar shows it"}]},
        },
    ]
    projection, applied = replay_recorded_mutations(seed, history[:1])
    assert projection["t1"]["cancelled"] is True
    projection, applied = replay_recorded_mutations(seed, history)
    assert projection["t1"]["cancelled"] is False
    assert projection["t1"]["cancellation_reason"] == ""
    assert [item["event"] for item in applied] == ["batch_cancel", "batch_restore"]


@pytest.mark.parametrize("order", [("cancel", "restore"), ("restore", "cancel")])
def test_batch_refuses_cancelling_and_restoring_the_same_tournament(
    tmp_path: Path, order: tuple[str, str]
) -> None:
    """History replay applies cancellations before restorations, so either order is refused."""
    _work_dir, root = _promote(tmp_path)
    before = (_schedule_bytes(root), _decisions_bytes(root))
    with pytest.raises(SeasonStateError, match="both cancelled and restored"):
        batch_maintenance(
            season="2026-2027",
            root=root,
            operations=[{"op": op, "tournament_id": "u10-c-20261018"} for op in order],
            scope=["u10-c-20261018"],
            request_id="cancel-and-restore",
            actor="tester",
            dry_run=True,
        )
    assert (_schedule_bytes(root), _decisions_bytes(root)) == before


def test_batch_cancel_one_and_restore_another_attributes_only_the_net_count_change(
    tmp_path: Path,
) -> None:
    """Teams in both tournaments net to zero; only the others carry a count change."""
    _work_dir, root = _promote(tmp_path)
    # u10-a (K1, X1, Y1, Z1) is cancelled first; u10-b (K1, X1, W1, V1) shares K1 and X1.
    first = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[{"op": "cancel", "tournament_id": "u10-a-20260912", "reason": "lost ice"}],
        scope=["u10-a-20260912"],
        request_id="cancel-a-first",
        actor="tester",
        dry_run=True,
    )
    codes = ("participation_count_changed", "temporal_coverage_materially_worse")
    accepted = sorted(
        {
            f"{item['club']}|{item['team']}|U10={item['code']}"
            for item in first["regression_acceptance"]["unaccepted_regressions"]
            if item["code"] in codes
        }
    )
    batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[{"op": "cancel", "tournament_id": "u10-a-20260912", "reason": "lost ice"}],
        scope=["u10-a-20260912"],
        request_id="cancel-a-first",
        actor="tester",
        accept_regressions=accepted,
        accept_regression_reason="ice unavailable; participants accept one fewer appearance",
    )

    # Restore A and cancel B in one batch: K1 and X1 lose B and regain A (net zero).
    preview = batch_maintenance(
        season="2026-2027",
        root=root,
        operations=[
            {"op": "restore", "tournament_id": "u10-a-20260912"},
            {"op": "cancel", "tournament_id": "u10-b-20260920", "reason": "swap which one is lost"},
        ],
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="restore-a-cancel-b",
        actor="tester",
        dry_run=True,
    )
    count_teams = {
        item["team"]
        for item in preview["regression_acceptance"]["unaccepted_regressions"]
        if item["code"] == "participation_count_changed"
    }
    # Y1/Z1 regain an appearance, W1/V1 lose one; K1/X1 net to zero.
    assert count_teams == {"Y1", "Z1", "W1", "V1"}
    assert "K1" not in count_teams and "X1" not in count_teams


def _svc_batch(*, service, **kwargs):
    return batch_service(service, **kwargs)


_ACCEPT_SINGLE_APPEARANCE = ["W1=temporal_coverage_materially_worse"]


def _replace_ops() -> list[dict]:
    return [
        {"op": "replace_participant", "tournament_id": "u10-a-20260912", "remove_team": "Y1", "add_team": "C1",
         "removal_reason": "Y asked to leave"},
        {"op": "replace_participant", "tournament_id": "u10-b-20260920", "remove_team": "W1", "add_team": "D1",
         "removal_reason": "W asked to leave"},
    ]


def test_batch_replace_participant_covers_several_tournaments_atomically(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    preview = _svc_batch(
        season="2026-2027",
        service=CanonicalSeasonService(root=root),
        operations=_replace_ops(),
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="late-team-room",
        actor="tester",
        dry_run=True,
        accept_regressions=_ACCEPT_SINGLE_APPEARANCE,
        accept_regression_reason="displaced single-appearance teams reviewed",
    )
    assert [r["removed_team"]["label"] for r in preview["replacements"]] == ["Y1", "W1"]
    assert [r["added_team"]["label"] for r in preview["replacements"]] == ["C1", "D1"]
    assert {"Y|Y1|U10", "W|W1|U10", "C|C1|U10", "D|D1|U10"} <= set(preview["team_consequences"])
    assert preview["dry_run"] is True
    before = _schedule_bytes(root)

    # A stale token refuses before any write.
    with pytest.raises(SeasonStateError):
        _svc_batch(
            season="2026-2027",
            service=CanonicalSeasonService(root=root),
            operations=_replace_ops(),
            scope=["u10-a-20260912", "u10-b-20260920"],
            request_id="late-team-room",
            actor="tester",
            expected_revision="stale-revision",
        )
    assert _schedule_bytes(root) == before

    result = _svc_batch(
        season="2026-2027",
        service=CanonicalSeasonService(root=root),
        operations=_replace_ops(),
        scope=["u10-a-20260912", "u10-b-20260920"],
        request_id="late-team-room",
        actor="tester",
        expected_revision=preview["before_canonical_revision"],
        expected_token=preview["reviewed_token"],
        accept_regressions=_ACCEPT_SINGLE_APPEARANCE,
        accept_regression_reason="displaced single-appearance teams reviewed",
    )
    assert result["committed"] is True, result.get("refusal_reasons")
    by_id = _tournaments_by_id(root)
    assert {t["label"] for t in by_id["u10-a-20260912"]["teams"]} == {"K1", "X1", "C1", "Z1"}
    assert {t["label"] for t in by_id["u10-b-20260920"]["teams"]} == {"K1", "X1", "D1", "V1"}


def test_batch_replace_participant_requires_all_fields_and_a_registered_incoming_team(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    with pytest.raises(SeasonStateError):
        _svc_batch(
            season="2026-2027", service=CanonicalSeasonService(root=root), scope=["u10-a-20260912"], request_id="r", actor="t",
            operations=[{"op": "replace_participant", "tournament_id": "u10-a-20260912", "remove_team": "Z1"}],
        )
    with pytest.raises(SeasonStateError, match="not a registered"):
        _svc_batch(
            season="2026-2027", service=CanonicalSeasonService(root=root), scope=["u10-a-20260912"], request_id="r", actor="t",
            operations=[
                {"op": "replace_participant", "tournament_id": "u10-a-20260912", "remove_team": "Z1", "add_team": "NOPE"}
            ],
        )


def test_team_slot_ranking_lists_future_slots_with_displaced_team_and_verdicts(tmp_path: Path) -> None:
    _work_dir, root = _promote(tmp_path)
    service = CanonicalSeasonService(root=root)
    before = _schedule_bytes(root)

    result = service.team_slot_candidates(season="2026-2027", team_label="C1", today="2026-09-15")

    assert before == _schedule_bytes(root)  # read-only
    assert result["team"]["label"] == "C1"
    # The 12 Sep tournament is in the past relative to the cutoff; C1 already plays c.
    assert {c["tournament_id"] for c in result["candidates"]} == {"u10-b-20260920", "u10-c-20261018"}
    by_id = {c["tournament_id"]: c for c in result["candidates"]}
    assert all(c["verdict"]["blockers"] == ["already_participant"] for c in result["candidates"] if c["tournament_id"] == "u10-c-20261018")
    assert {c["displaced_team"]["label"] for c in result["candidates"] if c["tournament_id"] == "u10-b-20260920"} == {"K1", "X1", "W1", "V1"}
    assert by_id["u10-b-20260920"]["rank"] >= 1
    # Hosts cannot be displaced from their own tournament.
    host = next(c for c in result["candidates"] if c["displaced_team"]["label"] == "X1")
    assert host["verdict"]["applicable"] is False

    with pytest.raises(SeasonStateError):
        service.team_slot_candidates(season="2026-2027", team_label="NOPE")


def test_published_history_replay_applies_batch_replacements() -> None:
    from tournament_scheduler.publication.mutation_history import replay_recorded_mutations

    def key(club: str, label: str) -> str:
        return "␟".join([club, label, "U10"]) if False else None  # placeholder, replaced below

    from tournament_scheduler.publication.baseline import PARTICIPANT_SEPARATOR as sep

    old, new, keep = (sep.join(p) for p in (("Y", "Y1", "U10"), ("C", "C1", "U10"), ("K", "K1", "U10")))
    seed = {
        "t1": {
            "id": "t1", "date": "2026-09-12", "start_time": "10:00", "duration_minutes": 120,
            "end_time": "12:00", "arena": "Arena A", "host_club": "K", "age_group": "U10",
            "participants": [keep, old],
        }
    }
    history = [
        {
            "event": "batch_maintenance",
            "details": {
                "replacements": [
                    {
                        "tournament_id": "t1",
                        "age_group": "U10",
                        "removed_team": {"club": "Y", "label": "Y1", "age_group": "U10"},
                        "added_team": {"club": "C", "label": "C1", "age_group": "U10"},
                    }
                ]
            },
        }
    ]
    projection, applied = replay_recorded_mutations(seed, history)
    assert set(projection["t1"]["participants"]) == {keep, new}
    assert [item["event"] for item in applied] == ["batch_replacement"]
