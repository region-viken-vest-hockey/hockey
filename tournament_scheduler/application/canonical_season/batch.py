"""Atomic scoped batch maintenance over one in-memory candidate."""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from tournament_scheduler.season.state import (
    canonical_state_revision,
    compute_canonical_state_revision,
    schedule_fingerprint,
)
from tournament_scheduler.season.change_protections import (
    append_change_protections,
    build_move_protections,
    build_net_roster_protections,
    protection_violations,
)
from tournament_scheduler.season.request_constraints import (
    compare_request_constraint_violations,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalRevisionConflictError,
    SeasonStateError,
)
from tournament_scheduler.planning.derived_state import reconcile_plan_derived_state
from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.participation.withdrawals import (
    append_withdrawal_records,
    build_withdrawal_records,
    effective_from_for_tournaments,
    project_into_problem,
)

from .shared import (
    _operator_identity,
    _now_iso,
    _append_decision_history,
    _reconcile_decisions,
    _resolve_plan_problem,
    _guest_reservation_signature,
    _placement_snapshot,
)
from .booked_fairness import impacted_booked_fairness
from .move_construction import construct_move_candidate
from .placement_authorization import evaluate_scoped_placement, record_placement_exceptions, refusal_messages
from .reviewed_scenario import ReviewedScenarioChangedError, reviewed_plan_fingerprint, reviewed_scenario_token
from .removal_policy import (
    evaluate_removal_consequences,
    require_no_avoidable_underfill,
    require_registered_removal_target,
)
from .batch_add import addition_batch_consequences, apply_batch_addition
from .batch_new_tournament import (
    ADD_TOURNAMENT,
    apply_new_tournament,
    new_tournament_ids,
    new_tournament_memberships,
    new_tournament_protections,
)
from .batch_operations import (
    _batch_operation_tournament_ids,
    _normalize_batch_operation,
)
from .batch_replace import (
    apply_batch_replacement,
    replacement_batch_consequences,
)
from .played_lock import CORRECTION_HINT, OPERATOR_CORRECTION, played_changes
from .roster import _apply_swap_to_plan
from .withdrawal import _apply_remove_participant_to_plan

from tournament_scheduler.booking.calendar_bookings import (
    release_booking_authority_for_new_cancellations,
)
from .cancellation import _apply_cancel_to_plan, final_cancellation_ids, held_back_ids, withdraw_cancelled_approvals
from .cancel_restore_consequences import (
    _cancelled_appearances,
    _participation_acceptance_scope,
    restoration_team_consequences,
)
from .restoration import _apply_restore_to_plan

def batch_maintenance(
    service,
    *,
    season: str,
    operations: list[Mapping[str, Any]],
    scope: list[str] | None = None,
    problem: dict[str, Any] | None = None,
    actor: str | None = None,
    note: str = "",
    dry_run: bool = False,
    request_id: str | None = None,
    placement_exceptions: Sequence[Mapping[str, Any]] | None = None,
    accept_regressions: list[Any] | None = None,
    accept_regression_reason: str | None = None,
    accept_reviewed_consequences: str | None = None,
    expected_revision: str | None = None,
    expected_token: str | None = None,
    include_booked_fairness: bool = True,
    played_correction: str | None = None,
) -> dict[str, Any]:
    """Compose several canonical mutations against one in-memory candidate.

    Request constraints are hard: every single ``move`` / ``swap`` / generic
    ``apply`` commit must leave the whole season satisfying every active
    constraint. When one operator request records several independent
    violations, no single mutation can satisfy the whole active set. This
    boundary applies an explicitly scoped set of operations to one in-memory
    copy of the current canonical plan, runs the complete authoritative
    gates once on the final candidate, and commits exactly once.

    The caller declares the affected tournament ids. Every operation must
    reference only in-scope tournaments, and any tournament that changes
    outside the declared scope refuses the whole batch. No canonical state
    is written until every gate passes; an invalid final candidate (or a
    batch that leaves any active request constraint violated) is refused
    without a partial write. It is generic: nothing here is specific to one
    real-world request or calendar.

    ``expected_revision`` binds the batch to the canonical revision the caller
    reviewed. A different current revision refuses the batch, and the commit is
    a compare-and-swap against the same revision, so a writer that lands between
    this read and the commit also refuses the batch without a partial write.

    Every report carries ``reviewed_token``, which identifies the normalized
    scenario, its scope, request id, gate inputs and candidate. ``expected_token``
    makes apply require that exact reviewed identity; a mismatch refuses before
    any write, even when the revision still matches.

    ``include_booked_fairness=False`` leaves out the booked-participation report. It
    is the slowest part and no gate reads it, so a search over many scenarios skips it.

    A tournament that has been played is locked. ``played_correction`` is the reason an
    operator gives for correcting what was recorded about one; every other gate still applies.
    """

    correction = str(played_correction or "").strip()
    if played_correction is not None and not correction:
        raise SeasonStateError("Refusing canonical batch: a correction of a played tournament needs a reason")

    if not operations:
        raise SeasonStateError("Refusing canonical batch: at least one operation is required")
    resolved_request_id = str(request_id or "").strip()
    if not resolved_request_id:
        raise SeasonStateError(
            "Refusing canonical batch: a stable --request-id is required so the batch is auditable"
        )
    normalized_operations = [
        _normalize_batch_operation(operation) for operation in operations
    ]
    # Decision history records cancellations and restorations in separate lists
    # and replays cancellations first, so one tournament cannot be both
    # cancelled and restored in the same batch: its net outcome would depend on
    # an order the replay does not keep. Any other change to it would be lost.
    cancelled_op_ids = {
        str(op["tournament_id"]) for op in normalized_operations if op["op"] == "cancel"
    }
    contradictory = sorted(
        cancelled_op_ids
        & {
            tournament_id
            for op in normalized_operations
            if op["op"] not in ("cancel", ADD_TOURNAMENT)
            for tournament_id in _batch_operation_tournament_ids(op)
        }
    )
    if contradictory:
        raise SeasonStateError(
            "Refusing canonical batch: a tournament cannot be both cancelled and restored "
            "or changed in one batch: " + ", ".join(contradictory)
        )
    # A cancellation deliberately removes one appearance from every participant
    # of that tournament and a restoration gives it back. Only a batch that
    # actually cancels or restores a tournament may widen the acceptable-
    # regression codes to include that participation change, and only for
    # teams that played in a cancelled or restored tournament.
    cancel_requested = any(
        operation.get("op") in ("cancel", "restore") for operation in normalized_operations
    )
    from tournament_scheduler.participation.team_schedule_quality import (
        ACCEPTABLE_REGRESSION_CODES,
        CANCEL_ACCEPTABLE_REGRESSION_CODES,
        PARTICIPATION_COUNT_CHANGED,
        RegressionAcceptanceError,
        ReviewedConsequenceError,
        apply_reviewed_consequence_acceptance,
        parse_regression_acceptances,
        regression_acceptance_refusals,
    )

    try:
        regression_acceptances = parse_regression_acceptances(
            accept_regressions,
            accept_regression_reason,
            allowed_codes=(
                CANCEL_ACCEPTABLE_REGRESSION_CODES
                if cancel_requested
                else ACCEPTABLE_REGRESSION_CODES
            ),
        )
    except RegressionAcceptanceError as exc:
        raise SeasonStateError(f"Refusing canonical batch: {exc}") from exc
    scope_ids = {str(item).strip() for item in (scope or []) if str(item).strip()}
    if not scope_ids:
        raise SeasonStateError(
            "Refusing canonical batch: declare the affected tournament ids with --scope"
        )

    referenced_ids = sorted(
        {
            tournament_id
            for operation in normalized_operations
            for tournament_id in _batch_operation_tournament_ids(operation)
        }
    )
    referenced_outside_scope = [
        tournament_id for tournament_id in referenced_ids if tournament_id not in scope_ids
    ]

    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    resolved_problem = _resolve_plan_problem(schedule, problem, decisions)
    before_plan = schedule.get("plan") or {}
    before_fingerprint = str(schedule.get("revision") or schedule.get("fingerprint") or "")
    before_canonical_revision = canonical_state_revision(schedule, decisions)
    if expected_revision is not None and str(expected_revision) != before_canonical_revision:
        raise SeasonStateError(
            f"Refusing canonical batch: expected revision {expected_revision} is no longer "
            f"current ({before_canonical_revision}); preview again against the current revision"
        )
    before_tournaments = {
        str(tournament.get("id") or ""): tournament
        for tournament in before_plan.get("tournaments", []) or []
        if tournament.get("id")
    }
    created_ids = new_tournament_ids(normalized_operations, plan=before_plan, decisions=decisions)
    unknown_scope_ids = sorted(scope_ids - set(before_tournaments) - created_ids)
    if unknown_scope_ids:
        raise SeasonStateError(
            "Refusing canonical batch: scope names unknown tournament ids: "
            + ", ".join(unknown_scope_ids)
        )

    candidate_plan = copy.deepcopy(before_plan)
    now = _now_iso()
    resolved_actor = _operator_identity(actor)

    applied_moves: list[dict[str, Any]] = []
    applied_swaps: list[dict[str, Any]] = []
    applied_cancellations: list[dict[str, Any]] = []
    applied_restorations: list[dict[str, Any]] = []
    applied_removals: list[dict[str, Any]] = []
    applied_replacements: list[dict[str, Any]] = []
    applied_additions: list[dict[str, Any]] = []
    new_tournaments: list[dict[str, Any]] = []
    # A durable withdrawal is one decision per team identity; the affected
    # tournament ids are provenance, not the scope of the eligibility
    # reduction. Collect every reconciled removal and build one record each.
    reconciled_withdrawals: dict[tuple[str, str, str], set[str]] = {}
    withdrawal_records: list[dict[str, Any]] = []
    new_protections: list[dict[str, Any]] = []

    for operation in normalized_operations:
        op = operation["op"]
        if op == "move":
            result = construct_move_candidate(
                candidate_plan,
                tournament_id=operation["tournament_id"],
                date=operation.get("date"),
                arena=operation.get("arena"),
                host_club=operation.get("host_club"),
                start_time=operation.get("start_time"),
                problem=resolved_problem,
                allow_cross_half=bool(operation.get("allow_cross_half", False)),
            )
            applied_moves.append(
                {
                    "tournament_id": operation["tournament_id"],
                    "changed": bool(result["changed"]),
                    "old_placement": result["original_placement"],
                    "new_placement": _placement_snapshot(result["tournament"]),
                }
            )
        elif op == "swap_participants":
            result = _apply_swap_to_plan(
                candidate_plan,
                tournament_a_id=operation["tournament_a"],
                team_a_label=operation["team_a"],
                tournament_b_id=operation["tournament_b"],
                team_b_label=operation["team_b"],
                problem=resolved_problem,
            )
            applied_swaps.append(
                {
                    "tournament_a_id": operation["tournament_a"],
                    "tournament_b_id": operation["tournament_b"],
                    "team_a": {
                        key: result["team_a"].get(key)
                        for key in ("club", "label", "age_group")
                    },
                    "team_b": {
                        key: result["team_b"].get(key)
                        for key in ("club", "label", "age_group")
                    },
                    "identity_a": result["identity_a"],
                    "identity_b": result["identity_b"],
                    "age_group": result["age_group"],
                }
            )
        elif op == "cancel":
            applied_cancellations.append(
                _apply_cancel_to_plan(
                    candidate_plan,
                    tournament_id=operation["tournament_id"],
                    reason=str(operation.get("reason") or ""),
                    actor=resolved_actor,
                    now=now,
                    final=operation.get("final") is True,
                    held_back=operation["tournament_id"] in held_back_ids(before_plan, decisions),
                )
            )
        elif op == "restore":
            applied_restorations.append(
                _apply_restore_to_plan(
                    candidate_plan,
                    tournament_id=operation["tournament_id"],
                    reason=str(operation.get("reason") or ""),
                )
            )
        elif op == "remove_participant":
            removal = _apply_remove_participant_to_plan(
                candidate_plan,
                tournament_id=operation["tournament_id"],
                remove_team_label=operation["remove_team"],
                problem=resolved_problem,
            )
            applied_removals.append(
                {
                    "tournament_id": operation["tournament_id"],
                    "age_group": removal["age_group"],
                    "removed_team": {
                        "club": removal["removed_identity"][0],
                        "label": removal["removed_identity"][1],
                        "age_group": removal["removed_identity"][2],
                    },
                    "reconcile_withdrawal": bool(operation.get("reconcile_withdrawal", False)),
                }
            )
            if operation.get("reconcile_withdrawal"):
                removed_identity = (
                    removal["removed_identity"][0],
                    removal["removed_identity"][1],
                    removal["removed_identity"][2],
                )
                require_registered_removal_target(
                    resolved_problem,
                    removed_identity=removed_identity,
                    remove_team_label=operation["remove_team"],
                )
                reconciled_withdrawals.setdefault(removed_identity, set()).add(
                    str(operation["tournament_id"])
                )
        elif op == "replace_participant":
            applied_replacements.append(
                apply_batch_replacement(candidate_plan, operation, problem=resolved_problem)
            )
        elif op == "add_participant":
            applied_additions.append(
                apply_batch_addition(candidate_plan, operation, problem=resolved_problem)
            )
        elif op == ADD_TOURNAMENT:
            new_tournaments.append(apply_new_tournament(candidate_plan, operation, problem=resolved_problem))
        else:  # pragma: no cover - normalization already rejects unknown operators
            raise SeasonStateError(f"Unsupported batch operation {op!r}")

    for identity, tournament_ids in sorted(reconciled_withdrawals.items()):
        withdrawal_records.extend(
            build_withdrawal_records(
                team={
                    "club": identity[0],
                    "label": identity[1],
                    "age_group": identity[2],
                },
                tournament_ids=sorted(tournament_ids),
                request_id=resolved_request_id,
                actor=resolved_actor,
                note=note,
                created_at=now,
                source_revision=before_canonical_revision,
                effective_from=effective_from_for_tournaments(
                    candidate_plan, sorted(tournament_ids)
                ),
            )
        )

    # A removal without a withdrawal reconciliation keeps the full registered
    # pool, so an avoidably underfilled result must fail closed exactly as the
    # single-operation path does. Use the shared eligibility boundary rather
    # than relying on the generic final verification message.
    non_reconciled_removal_ids = [
        str(removal["tournament_id"])
        for removal in applied_removals
        if not removal.get("reconcile_withdrawal")
    ]
    if non_reconciled_removal_ids and resolved_problem:
        require_no_avoidable_underfill(
            candidate_plan, resolved_problem, non_reconciled_removal_ids
        )

    # Returns a new mapping and leaves ``decisions`` untouched, so a refused batch writes nothing.
    released_decisions = release_booking_authority_for_new_cancellations(
        decisions,
        before_plan=before_plan,
        after_plan=candidate_plan,
        now=now,
        operation="batch_maintenance",
    )
    cancelled_for_good = final_cancellation_ids(applied_cancellations)
    released_decisions = withdraw_cancelled_approvals(
        released_decisions, cancelled_for_good, now=now, actor=resolved_actor, reason=note
    )

    candidate_tournaments = {
        str(tournament.get("id") or ""): tournament
        for tournament in candidate_plan.get("tournaments", []) or []
        if tournament.get("id")
    }

    # A batch-created withdrawal record must reduce the eligible shape pool for
    # the *candidate* verification while the current state is still verified
    # against the un-reconciled pool it actually has. Projecting against the
    # final candidate plan also prevents a mixed batch that deliberately
    # restores a participant from carrying a stale eligibility reduction; the
    # verifier's ``withdrawn_team_participating`` rule independently keeps the
    # durable withdrawal authoritative.
    candidate_problem = (
        project_into_problem(
            resolved_problem, records=withdrawal_records, plan=candidate_plan
        )
        if resolved_problem
        else resolved_problem
    )

    # Roster protections, like placement protections below, are derived from
    # the original -> final membership, so chained operations protect only their
    # net result (no transient or undone assignment is protected).
    for source_event, tournament_ids in (
        ("participant_swap", scope_ids if applied_swaps else set()),
        ("participant_removal", {str(item["tournament_id"]) for item in applied_removals}),
        ("participant_replacement", {str(item["tournament_id"]) for item in applied_replacements}),
        ("participant_addition", {str(item["tournament_id"]) for item in applied_additions}),
    ):
        known = {protection["id"] for protection in new_protections}
        new_protections.extend(
            protection
            for protection in build_net_roster_protections(
                before_plan=before_plan,
                after_plan=candidate_plan,
                tournament_ids=tournament_ids,
                request_id=resolved_request_id,
                actor=resolved_actor,
                note=note,
                created_at=now,
                source_revision=before_canonical_revision,
                source_event=source_event,
            )
            if protection["id"] not in known
        )

    # Placement protections are derived from the final pre-batch -> final
    # difference, so a repeated move of one tournament protects the result.
    for tournament_id in sorted(scope_ids):
        before_tournament = before_tournaments.get(tournament_id)
        after_tournament = candidate_tournaments.get(tournament_id)
        if before_tournament is None or after_tournament is None:
            continue
        before_placement = _placement_snapshot(before_tournament)
        after_placement = _placement_snapshot(after_tournament)
        changed_fields = {
            field: after_placement.get(field)
            for field in ("date", "arena", "host_club", "start_time")
            if before_placement.get(field) != after_placement.get(field)
        }
        if changed_fields:
            new_protections.extend(
                build_move_protections(
                    tournament_id=tournament_id,
                    changed_fields=changed_fields,
                    request_id=resolved_request_id,
                    actor=resolved_actor,
                    note=note,
                    created_at=now,
                    source_revision=before_canonical_revision,
                )
            )

    new_protections.extend(
        new_tournament_protections(
            candidate_plan, created_ids, request_id=resolved_request_id, actor=resolved_actor, note=note,
            created_at=now, source_revision=before_canonical_revision,
        )
    )

    from tournament_scheduler.season.baseline_overlay import (
        build_canonical_baseline,
        change_cost,
        verify_canonical_locks,
    )

    baseline = build_canonical_baseline(schedule, decisions)
    before_verification = (
        verify_canonical_candidate(dict(before_plan), resolved_problem)
        if resolved_problem
        else verify_canonical_candidate(dict(before_plan))
    )
    verification_result = (
        verify_canonical_candidate(
            candidate_plan, candidate_problem, baseline_verification=before_verification
        )
        if candidate_problem
        else verify_canonical_candidate(
            candidate_plan, baseline_verification=before_verification
        )
    )
    played_tournament_changes = played_changes(before_plan, candidate_plan)
    operational_acceptability = evaluate_scoped_placement(
        before_plan,
        before_verification,
        candidate_plan,
        verification_result,
        problem=candidate_problem,
        revision=before_canonical_revision,
        supplied=placement_exceptions,
        decisions=decisions,
        actor=actor,
        request_id=resolved_request_id,
    )
    lock_violations = [
        item for item in verify_canonical_locks(baseline, candidate_plan) if item["tournament_id"] not in cancelled_for_good
    ]
    # The commit also checks what this batch adds, so a preview must do the same.
    protected_decisions = dict(decisions)
    append_change_protections(protected_decisions, new_protections)
    existing_protection_violations = protection_violations(candidate_plan, protected_decisions)
    constraint_comparison = compare_request_constraint_violations(
        before_plan, candidate_plan, decisions
    )
    # A tournament this same batch cancels is expected to release its active
    # reservations as part of that cancellation (see `_apply_cancel_to_plan`);
    # that is the one deliberate, fully-provenanced guest-state change this
    # invariant must not also flag as a silent/incidental one.
    cancelled_ids = {str(entry["tournament_id"]) for entry in applied_cancellations}
    before_guest_signature = {
        tid: slots
        for tid, slots in _guest_reservation_signature(before_plan).items()
        if tid not in cancelled_ids
    }
    after_guest_signature = {
        tid: slots
        for tid, slots in _guest_reservation_signature(candidate_plan).items()
        if tid not in cancelled_ids
    }
    guest_integrity_ok = before_guest_signature == after_guest_signature

    hosting_transfers: list[dict[str, Any]] = []
    if candidate_problem:
        from tournament_scheduler.hosting.responsibility import (
            unexplained_responsibility_transfers,
        )

        hosting_transfers = unexplained_responsibility_transfers(
            before_plan, candidate_plan, candidate_problem
        )

    changed_ids = sorted(
        tournament_id
        for tournament_id, tournament in candidate_tournaments.items()
        if before_tournaments.get(tournament_id) != tournament
    )
    missing_ids = sorted(set(before_tournaments) - set(candidate_tournaments))
    changed_ids = sorted(set(changed_ids) | set(missing_ids))
    changed_outside_scope = [
        tournament_id for tournament_id in changed_ids if tournament_id not in scope_ids
    ]

    team_consequences: dict[str, Any] = {}
    if applied_swaps:
        from tournament_scheduler.participation.team_schedule_quality import (
            compare_team_schedule_consequence,
        )

        # Each affected team is analysed once, original -> final plan, keyed by
        # its full identity: chained swaps may move several distinct teams
        # with one label through the same tournament.
        for swap in applied_swaps:
            for identity in (swap["identity_a"], swap["identity_b"]):
                key = "|".join(str(part) for part in identity)
                if key in team_consequences:
                    continue
                team_consequences[key] = compare_team_schedule_consequence(
                    before_plan,
                    candidate_plan,
                    tuple(identity),
                    problem=resolved_problem,
                )
    removed_identities = [
        (
            removal["removed_team"]["club"],
            removal["removed_team"]["label"],
            removal["removed_team"]["age_group"],
        )
        for removal in applied_removals
    ]
    # A team that a replacement or addition brings in is judged for that role, whichever other
    # operation touches the same tournament. A team the batch also removes keeps the role of a
    # removed team where the removal judges it, and is judged as brought in everywhere else.
    removed_keys = {"|".join(identity) for identity in removed_identities}
    substitution_consequences = replacement_batch_consequences(
        before_plan, candidate_plan,
        [*applied_replacements, *applied_additions, *new_tournament_memberships(new_tournaments)],
        problem=resolved_problem,
    )
    for key, consequence in substitution_consequences.items():
        if key not in removed_keys:
            team_consequences.setdefault(key, consequence)
    removed_team_consequences: dict[str, Any] = {}
    if applied_removals:
        # The withdrawn team's own shortfall is the operator's deliberate
        # decision; only the remaining participants can block the batch. The
        # shared boundary keeps this identical to the single-operation path.
        removal_ids = [str(removal["tournament_id"]) for removal in applied_removals]
        removed_team_consequences, removal_retained = evaluate_removal_consequences(
            before_plan,
            candidate_plan,
            problem=candidate_problem,
            removed_identities=removed_identities,
            tournament_ids=removal_ids,
        )
        for key, consequence in removal_retained.items():
            team_consequences.setdefault(key, consequence)
    for key, consequence in substitution_consequences.items():
        team_consequences.setdefault(key, consequence)
    for key, consequence in addition_batch_consequences(
        before_plan, candidate_plan, applied_additions, problem=candidate_problem
    ).items():
        team_consequences.setdefault(key, consequence)
    cancelled_ids = [
        str(cancellation.get("tournament_id") or "")
        for cancellation in applied_cancellations
    ]
    cancelled_appearances = _cancelled_appearances(before_plan, cancelled_ids)
    restored_appearances = _cancelled_appearances(
        candidate_plan,
        [str(restoration["tournament_id"]) for restoration in applied_restorations],
    )
    if cancelled_ids:
        # A cancellation removes one appearance from every participant of the
        # cancelled tournament, so those retained teams get the same
        # before->final consequence analysis as a roster change. A team the
        # batch also withdrew keeps its deliberate removed-role shortfall
        # exemption instead of being re-flagged as a cancellation loss.
        _cancelled_removed, cancelled_retained = evaluate_removal_consequences(
            before_plan,
            candidate_plan,
            problem=candidate_problem,
            removed_identities=removed_identities,
            tournament_ids=cancelled_ids,
        )
        for key, consequence in cancelled_retained.items():
            if key in removed_team_consequences:
                continue
            team_consequences.setdefault(key, consequence)
    team_consequences.update(
        {
            key: consequence
            for key, consequence in restoration_team_consequences(
                before_plan,
                candidate_plan,
                [str(restoration["tournament_id"]) for restoration in applied_restorations],
                problem=resolved_problem,
            ).items()
            if key not in team_consequences
        }
    )
    # Participation-count acceptance is scoped to the identities whose whole
    # before->final count loss is exactly the cancellation loss; an extra
    # unrelated count change still refuses. Every other accepted code keeps
    # its full scope.
    code_scope = None
    if cancel_requested:
        code_scope = {
            PARTICIPATION_COUNT_CHANGED: _participation_acceptance_scope(
                team_consequences, cancelled_appearances, restored_appearances
            )
        }
    reconcile_plan_derived_state(
        candidate_plan, verification_result, problem=candidate_problem
    )
    candidate_fingerprint = schedule_fingerprint(candidate_plan)
    candidate_cost = change_cost(baseline, candidate_plan)

    try:
        regression_acceptance_result = apply_reviewed_consequence_acceptance(
            team_consequences,
            regression_acceptances,
            code_scope=code_scope,
            reviewed_token=accept_reviewed_consequences,
            reviewed_reason=accept_regression_reason,
            baseline_revision=before_canonical_revision,
            plan_fingerprint=reviewed_plan_fingerprint(candidate_plan),
        )
    except ReviewedConsequenceError as exc:
        raise SeasonStateError(f"Refusing canonical batch: {exc}") from exc
    regression_acceptance = regression_acceptance_result["evaluation"]
    consequence_acceptable = bool(regression_acceptance["acceptable"])

    refusal_reasons: list[str] = []
    if referenced_outside_scope:
        refusal_reasons.append(
            "operations reference tournaments outside the declared scope: "
            + ", ".join(referenced_outside_scope)
        )
    if changed_outside_scope:
        refusal_reasons.append(
            "tournaments outside the declared scope changed: "
            + ", ".join(changed_outside_scope)
        )
    if not verification_result.get("ok", True):
        refusal_reasons.append("final candidate fails hard verification")
    if not operational_acceptability["ok"]:
        refusal_reasons.append(
            "final candidate newly introduces operational placement work: "
            + refusal_messages(operational_acceptability)
        )
    if lock_violations:
        refusal_reasons.append("final candidate violates an approval/lock")
    if played_tournament_changes and not correction:
        refusal_reasons.append(
            "; ".join(item["message"] for item in played_tournament_changes) + f"; {CORRECTION_HINT}"
        )
    if existing_protection_violations:
        refusal_reasons.append(
            "final candidate would undo an accepted change protection"
        )
    if not guest_integrity_ok:
        refusal_reasons.append("final candidate would change reserved guest slots")
    if hosting_transfers:
        refusal_reasons.append("final candidate transfers hosting responsibility")
    if constraint_comparison["regressions"]:
        refusal_reasons.append(
            f"final candidate introduces or worsens "
            f"{len(constraint_comparison['regressions'])} active "
            "request-constraint violation(s)"
        )
    refusal_reasons.extend(
        f"final candidate {reason}" if reason.startswith("materially") else reason
        for reason in regression_acceptance_refusals(regression_acceptance)
    )

    updated_schedule = {
        **schedule,
        "updated_at": now,
        "revision": candidate_fingerprint,
        "fingerprint": candidate_fingerprint,
        "plan": candidate_plan,
    }
    updated_decisions = {
        **released_decisions,
        "updated_at": now,
        "schedule_fingerprint": candidate_fingerprint,
        "decisions": _reconcile_decisions(released_decisions.get("decisions", {}), candidate_plan, now=now),
    }
    append_change_protections(updated_decisions, new_protections)
    if withdrawal_records:
        append_withdrawal_records(updated_decisions, withdrawal_records)

    report: dict[str, Any] = {
        "season": season,
        "dry_run": bool(dry_run),
        "request_id": resolved_request_id,
        "declared_scope": sorted(scope_ids),
        "operations": normalized_operations,
        "referenced_tournament_ids": referenced_ids,
        "referenced_outside_scope": referenced_outside_scope,
        "changed_tournament_ids": changed_ids,
        "changed_outside_scope": changed_outside_scope,
        "moves": applied_moves,
        "swaps": applied_swaps,
        "cancellations": applied_cancellations,
        "restorations": applied_restorations,
        "removals": applied_removals,
        "replacements": applied_replacements,
        "additions": applied_additions,
        "new_tournaments": new_tournaments,
        "removed_team_consequences": removed_team_consequences,
        "before_schedule_revision": before_fingerprint,
        "before_canonical_revision": before_canonical_revision,
        "candidate_schedule_revision": candidate_fingerprint,
        "verification_result": verification_result,
        "hard_verification_ok": bool(verification_result.get("ok", True)),
        "operational_acceptability": operational_acceptability,
        "operational_acceptable": bool(operational_acceptability.get("ok")),
        "lock_violations": lock_violations,
        "played_tournament_changes": played_tournament_changes,
        "played_correction": correction,
        "change_protection_violations": existing_protection_violations,
        "change_protection_acceptable": not existing_protection_violations,
        "guest_reservation_integrity": {
            "ok": guest_integrity_ok,
            "before": before_guest_signature,
            "after": after_guest_signature,
        },
        "hosting_responsibility_transfers": hosting_transfers,
        "hosting_responsibility_ok": not hosting_transfers,
        "request_constraint_violations": constraint_comparison["candidate_violations"],
        "remaining_request_constraint_violations": constraint_comparison["candidate_violations"],
        "request_constraint_regressions": constraint_comparison["regressions"],
        "request_constraint_unchanged_violations": constraint_comparison["unchanged"],
        "request_constraint_acceptable": constraint_comparison["acceptable"],
        "team_consequences": team_consequences,
        "consequence_acceptable": consequence_acceptable,
        "regression_acceptance": regression_acceptance,
        "change_cost": candidate_cost,
        "protections_to_add": new_protections,
        "refused": bool(refusal_reasons),
        "refusal_reasons": refusal_reasons,
    }
    report["verdict"] = {
        "status": "safe_to_apply" if not refusal_reasons else "blocked",
        "applicable": not refusal_reasons,
        "checks": {
            "schedule_acceptable": bool(verification_result.get("ok", True)),
            "operational_acceptable": bool(operational_acceptability.get("ok")),
            "change_protection_acceptable": not existing_protection_violations,
            "guest_reservation_integrity": bool(guest_integrity_ok),
            "hosting_responsibility_acceptable": not hosting_transfers,
            "request_constraints_acceptable": bool(constraint_comparison["acceptable"]),
            "consequences_acceptable": bool(consequence_acceptable),
            "played_tournaments_unchanged": bool(correction) or not played_tournament_changes,
            "scope_respected": not (referenced_outside_scope or changed_outside_scope),
        },
        "blockers": list(refusal_reasons),
        "review": {
            "required": bool(regression_acceptance_result["review_required"]),
            "token": regression_acceptance_result["review_token"],
            "consequences": regression_acceptance_result["review_consequences"],
        },
    }

    gate_inputs = {
        "placement_exceptions": [dict(item) for item in placement_exceptions or []],
        "accept_regressions": list(accept_regressions or []),
        "accept_regression_reason": str(accept_regression_reason or ""),
        "accept_reviewed_consequences": str(accept_reviewed_consequences or ""),
        **({"played_correction": correction} if correction else {}),
    }
    reviewed_token = reviewed_scenario_token(
        season=season,
        base_revision=before_canonical_revision,
        candidate_fingerprint=reviewed_plan_fingerprint(candidate_plan),
        operations=normalized_operations,
        scope=sorted(scope_ids),
        request_id=resolved_request_id,
        gate_inputs=gate_inputs,
        problem=resolved_problem,
    )
    report["reviewed_token"] = reviewed_token
    if include_booked_fairness:
        report["booked_fairness"] = impacted_booked_fairness(
            before_plan=before_plan,
            candidate_plan=candidate_plan,
            before_decisions=decisions,
            after_decisions=updated_decisions,
            problem=resolved_problem,
            changed_ids=changed_ids,
        )
    if not dry_run and expected_token is not None and str(expected_token) != reviewed_token:
        raise ReviewedScenarioChangedError(
            "Refusing canonical batch: the reviewed scenario no longer matches the preview "
            "(operations, scope, request id, gate inputs or candidate differ); preview again"
        )

    if dry_run:
        report["committed"] = False
        preview_schedule = {
            **schedule,
            "revision": candidate_fingerprint,
            "fingerprint": candidate_fingerprint,
            "plan": candidate_plan,
        }
        report["candidate_canonical_revision"] = compute_canonical_state_revision(
            preview_schedule, updated_decisions
        )
        return report

    if refusal_reasons:
        messages = "; ".join(refusal_reasons)
        if constraint_comparison["regressions"]:
            messages += ": " + "; ".join(
                str(item.get("message")) for item in constraint_comparison["regressions"]
            )
        raise SeasonStateError(f"Refusing canonical batch: {messages}")

    exception_details = record_placement_exceptions(updated_decisions, operational_acceptability)
    _append_decision_history(
        updated_decisions,
        event="batch_maintenance",
        tournament_id="",
        actor=actor,
        now=now,
        note=note,
        details={
            "request_id": resolved_request_id,
            "declared_scope": sorted(scope_ids),
            "changed_tournament_ids": changed_ids,
            "operations": normalized_operations,
            "before_schedule_revision": before_fingerprint,
            "after_schedule_revision": candidate_fingerprint,
            "before_canonical_revision": before_canonical_revision,
            "moves": applied_moves,
            "swaps": applied_swaps,
            "cancellations": applied_cancellations,
            "restorations": applied_restorations,
            "removals": applied_removals,
            "replacements": applied_replacements,
            "additions": applied_additions,
            "new_tournaments": new_tournaments,
            "protections_added": [
                str(protection.get("id") or "") for protection in new_protections
            ],
            "verification_ok": bool(verification_result.get("ok", True)),
            "operational_acceptable": bool(operational_acceptability.get("ok")),
            "accepted_regressions": regression_acceptance["accepted_regressions"],
            "reviewed_token": reviewed_token,
            **({"played_correction": correction} if correction else {}),
            **exception_details,
        },
    )
    updated_snapshot = snapshot.with_schedule(updated_schedule).with_decisions(updated_decisions)
    service._assert_published_sealed_reconciliation(updated_snapshot, action="batch")
    try:
        committed = service._commit(
            updated_snapshot, expected_revision=before_canonical_revision, played_may_change=OPERATOR_CORRECTION if correction else (),
        )
    except CanonicalRevisionConflictError as exc:
        raise SeasonStateError(
            "Refusing canonical batch: the canonical revision changed while the batch was being "
            "applied; nothing was written"
        ) from exc
    report["committed"] = True
    report["revision"] = committed.schedule.get("revision")
    report["canonical_state_revision"] = canonical_state_revision(
        committed.schedule, committed.decisions
    )
    return report
