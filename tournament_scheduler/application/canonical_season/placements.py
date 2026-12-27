"""Single-tournament placement moves."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.season.baseline_overlay import approval_fingerprint, resolve_approval
from tournament_scheduler.season.history_summary import (
    operational_acceptability_summary,
    verification_summary,
)
from tournament_scheduler.season.state import (
    canonical_state_revision,
    schedule_fingerprint,
)
from tournament_scheduler.season.change_protections import (
    append_change_protections,
    build_move_protections,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    SeasonStateError,
)
from tournament_scheduler.planning.verification import verify_canonical_candidate

from .move_gates import MoveDiagnostics, evaluate_move_gates
from .move_lock import locked_move_details
from .moved_start_times import release_start_times
from .played_lock import with_played_lock
from .placement_authorization import record_placement_exceptions, refusal_messages
from .single_operation_gate import refuse_on_verification
from .shared import (
    _operator_identity,
    _now_iso,
    _append_decision_history,
    _reconcile_decisions,
    _resolve_plan_problem,
    _placement_snapshot,
)

from .move_construction import CrossHalfMoveRefused, construct_move_candidate


def move_tournament(
    service,
    *,
    season: str,
    tournament_id: str,
    date: str | None = None,
    arena: str | None = None,
    host_club: str | None = None,
    start_time: str | None = None,
    problem: dict[str, Any] | None = None,
    actor: str | None = None,
    note: str = "",
    dry_run: bool = False,
    allow_cross_half: bool = False,
    run_id: str | None = None,
    request_id: str | None = None,
    placement_exceptions: Sequence[Mapping[str, Any]] | None = None,
    expected_revision: str | None = None,
    diagnostics: MoveDiagnostics | None = None,
) -> dict[str, Any]:
    """Apply or preview a bounded placement mutation to canonical state.

    A direct operator move and an automatic repair are semantically
    different, so a move onto known ``fixed_busy`` ice, an untrusted host
    calendar, or a host-controlled (``movable_busy``) slot is refused by
    default. Only a ``placement_exceptions`` entry for exactly this tournament,
    slot and rule authorizes it; there is no generic opt-in.
    """

    if not any(value is not None for value in (date, arena, host_club, start_time)):
        raise SeasonStateError(
            "Refusing canonical move: specify at least one target placement field"
        )
    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    before_fingerprint = str(schedule.get("revision") or schedule.get("fingerprint") or "")
    before_canonical_revision = canonical_state_revision(schedule, decisions)
    resolved_problem = _resolve_plan_problem(schedule, problem, decisions)
    plan = dict(schedule["plan"])
    tournaments = [dict(t) for t in plan.get("tournaments", [])]
    plan["tournaments"] = tournaments
    target = next((t for t in tournaments if str(t.get("id")) == tournament_id), None)
    if target is None:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {tournament_id}")
    if target.get("cancelled"):
        raise SeasonStateError(f"Tournament {tournament_id} is cancelled and cannot be moved")
    record = decisions.get("decisions", {}).get(tournament_id, {})
    resolved = resolve_approval(record, target)
    lock_details = locked_move_details(resolved, tournament_id=tournament_id, dry_run=dry_run)

    move_arguments: dict[str, Any] = dict(
        tournament_id=tournament_id,
        date=date,
        arena=arena,
        host_club=host_club,
        start_time=start_time,
        problem=resolved_problem,
    )
    try:
        move_result = construct_move_candidate(plan, allow_cross_half=allow_cross_half, **move_arguments)
    except CrossHalfMoveRefused as exc:
        if not dry_run or diagnostics is None or not diagnostics.collect_preconditions:
            raise
        # Read-only discovery may ask for every independent failure. The refusal
        # is recorded for the caller's verdict and never grants apply permission.
        diagnostics.precondition_refusals.append({"code": "crosses_planning_half", "message": str(exc)})
        move_result = construct_move_candidate(plan, allow_cross_half=True, **move_arguments)
    moved_tournament = move_result["tournament"]
    original_placement = move_result["original_placement"]
    if diagnostics is not None:
        diagnostics.record_move(move_result)
    if not move_result["changed"]:
        return schedule
    original_tournament_fingerprint = move_result["original_fingerprint"]

    before_verification = (
        verify_canonical_candidate(dict(schedule.get("plan") or {}), resolved_problem)
        if resolved_problem
        else verify_canonical_candidate(dict(schedule.get("plan") or {}))
    )
    result = (
        verify_canonical_candidate(
            plan, resolved_problem, baseline_verification=before_verification
        )
        if resolved_problem
        else verify_canonical_candidate(plan, baseline_verification=before_verification)
    )
    result = with_played_lock(result, schedule.get("plan") or {}, plan)
    refusal = refuse_on_verification(
        result, dry_run, season, schedule, "canonical mutation", "move_preview",
        {"tournament_id": tournament_id, **lock_details}
    )
    if refusal is not None and diagnostics is None:
        return refusal
    gates = evaluate_move_gates(
        schedule=schedule,
        decisions=decisions,
        before_verification=before_verification,
        plan=plan,
        verification=result,
        problem=resolved_problem,
        placement_exceptions=placement_exceptions,
        actor=actor,
        request_id=request_id,
        diagnostics=diagnostics,
    )
    if refusal is not None:
        return refusal
    operational_acceptability = gates.operational
    existing_protection_violations = gates.protection_violations
    constraint_comparison = gates.constraints

    now = _now_iso()
    fingerprint = schedule_fingerprint(plan)
    new_placement = _placement_snapshot(moved_tournament or target)
    changed_placement_fields = {
        field: new_placement.get(field)
        for field in ("date", "arena", "host_club", "start_time")
        if original_placement.get(field) != new_placement.get(field)
    }
    new_protections = build_move_protections(
        tournament_id=tournament_id,
        changed_fields=changed_placement_fields,
        request_id=str(request_id or ""),
        actor=_operator_identity(actor),
        note=note,
        created_at=now,
        source_revision=before_canonical_revision,
    )
    updated_schedule = dict(schedule)
    updated_schedule.update(
        {
            "updated_at": now,
            "revision": fingerprint,
            "fingerprint": fingerprint,
            "plan": plan,
        }
    )
    if dry_run:
        updated_schedule["dry_run"] = True
        updated_schedule["move_preview"] = {
            "tournament_id": tournament_id,
            "old_placement": original_placement,
            "new_placement": new_placement,
            "before_fingerprint": before_fingerprint,
            "after_fingerprint": fingerprint,
            "before_canonical_revision": before_canonical_revision,
            "verification_result": result,
            "run_id": run_id,
            "existing_change_protection_violations": existing_protection_violations,
            "change_protection_acceptable": not existing_protection_violations,
            "request_constraint_violations": constraint_comparison["candidate_violations"],
            "request_constraint_regressions": constraint_comparison["regressions"],
            "request_constraint_unchanged_violations": constraint_comparison["unchanged"],
            "request_constraint_acceptable": constraint_comparison["acceptable"],
            "operational_acceptability": operational_acceptability,
            "protections_to_add": new_protections,
            **({"outdated_start_times": gates.outdated_start_times} if gates.outdated_start_times else {}),
            "request_id": str(request_id or ""),
            **lock_details,
        }
        return updated_schedule

    if not operational_acceptability["ok"]:
        raise SeasonStateError(
            "Refusing canonical move: it newly introduces operational placement work: "
            + refusal_messages(operational_acceptability)
        )
    if existing_protection_violations:
        messages = "; ".join(
            str(item.get("message")) for item in existing_protection_violations
        )
        raise SeasonStateError(
            "Refusing canonical move: it would undo an accepted change: " + messages
        )
    if constraint_comparison["regressions"]:
        messages = "; ".join(
            str(item.get("message")) for item in constraint_comparison["regressions"]
        )
        raise SeasonStateError(
            "Refusing canonical move: it violates an active request constraint: " + messages
        )

    updated_decisions = release_start_times(
        decisions, gates.outdated_start_times, actor=_operator_identity(actor), now=now
    )
    updated_decisions["schedule_fingerprint"] = fingerprint
    updated_decisions["updated_at"] = now
    updated_decisions["decisions"] = _reconcile_decisions(
        updated_decisions.get("decisions", {}), plan, now=now
    )
    append_change_protections(updated_decisions, new_protections)
    exception_details = record_placement_exceptions(updated_decisions, operational_acceptability)
    _append_decision_history(
        updated_decisions,
        event="move",
        tournament_id=tournament_id,
        actor=actor,
        now=now,
        tournament_fingerprint=approval_fingerprint(moved_tournament or target),
        previous_fingerprint=original_tournament_fingerprint,
        note=note,
        details={
            "old_placement": original_placement,
            "new_placement": new_placement,
            "before_fingerprint": before_fingerprint,
            "after_fingerprint": fingerprint,
            "before_canonical_revision": before_canonical_revision,
            # The full whole-season verification result is repeated evidence,
            # not the move event itself: persist a bounded, verifiable summary
            # (counts + tournament-scoped findings + content hash) instead of
            # duplicating the full payload in every move entry. The exact full
            # result stays in the dry-run preview / CLI response above.
            "verification_summary": verification_summary(result, tournament_id=tournament_id),
            "operational_acceptability": operational_acceptability_summary(operational_acceptability),
            "run_id": run_id,
            "request_id": str(request_id or ""),
            **({"outdated_start_times": gates.outdated_start_times} if gates.outdated_start_times else {}),
            **exception_details,
        },
    )
    updated_snapshot = snapshot.with_schedule(updated_schedule).with_decisions(updated_decisions)
    service._assert_published_sealed_reconciliation(updated_snapshot, action="move")
    if exception_details and expected_revision is None:
        # The exception was reviewed against this revision, so the write is bound to it.
        expected_revision = before_canonical_revision
    committed = service._commit(updated_snapshot, expected_revision=expected_revision)
    return committed.schedule
