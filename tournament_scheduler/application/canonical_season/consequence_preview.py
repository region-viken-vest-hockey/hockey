"""Shared read-only consequence preview for scoped canonical operations.

Replacement, swap, move and removal each compute their own dry-run with the
same domain gates (verification, operational acceptability, change protections,
request constraints, guest reservations, hosting responsibility). Their result
shapes differ, so callers used to re-derive applicability from per-operation
fields. This module runs the existing dry-run for the requested operation and
normalizes its result through ``consequence_contract`` into one stable contract.

The preview never writes. It refuses to report on a stale expected revision,
and it verifies after the dry-run that the canonical revision is unchanged.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Mapping, Sequence

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.state import canonical_state_revision

from .batch import batch_maintenance
from .consequence_contract import (
    PREVIEW_CONTRACT,
    STATUS_BLOCKED,
    STATUS_SAFE_TO_APPLY,
    STATUS_STALE_REVISION,
    blocked_preview,
    build_preview,
    stale_preview,
)
from .booked_fairness import attach_move_booked_fairness
from .placement_authorization import reproduction_opt_ins
from .repair_consequences import repair_team_consequences

SUPPORTED_OPERATIONS = ("replace", "swap", "move", "remove", "batch", "repair")

__all__ = [
    "PREVIEW_CONTRACT",
    "STATUS_BLOCKED",
    "STATUS_SAFE_TO_APPLY",
    "STATUS_STALE_REVISION",
    "SUPPORTED_OPERATIONS",
    "blocked_preview",
    "build_preview",
    "preview_canonical_operation",
]


def preview_canonical_operation(
    service,
    *,
    operation: str,
    season: str,
    expected_revision: str | None = None,
    **arguments: Any,
) -> dict[str, Any]:
    """Return the normalized consequence preview for one scoped canonical operation.

    ``arguments`` are passed to the operation's existing service method with
    ``dry_run=True``. ``expected_revision`` binds the preview to the canonical
    revision the caller reviewed; a different current revision yields a
    ``stale_revision`` verdict without running the dry-run.
    """

    if operation not in SUPPORTED_OPERATIONS:
        raise ValueError(
            f"Unsupported preview operation {operation!r}; expected one of {', '.join(SUPPORTED_OPERATIONS)}"
        )

    before = service.load(season)
    current_revision = canonical_state_revision(before.schedule, before.decisions)
    changed_ids = _changed_tournament_ids(operation, arguments)

    if expected_revision is not None and str(expected_revision) != current_revision:
        return stale_preview(
            operation,
            season=season,
            current_revision=current_revision,
            changed_tournament_ids=changed_ids,
            expected_revision=str(expected_revision),
        )

    if operation == "repair":
        # A repair option is reproduced from the canonical revision it was
        # reviewed against; passing it through makes the dry-run refuse a
        # revision that changed after the stale check above.
        arguments = {**arguments, "expected_revision": current_revision}

    try:
        raw = _DISPATCH[operation](service, season=season, dry_run=True, **arguments)
    except SeasonStateError as exc:
        return blocked_preview(
            operation,
            season=season,
            current_revision=current_revision,
            changed_tournament_ids=changed_ids,
            message=str(exc),
        )

    after = service.load(season)
    if canonical_state_revision(after.schedule, after.decisions) != current_revision:
        raise RuntimeError(
            "Consequence preview changed canonical state; a dry-run must never write"
        )

    return build_preview(
        operation,
        season=season,
        current_revision=current_revision,
        changed_tournament_ids=changed_ids,
        raw=raw,
    )


def _changed_tournament_ids(operation: str, arguments: Mapping[str, Any]) -> list[str]:
    if operation == "batch":
        ids = list(arguments.get("scope") or [])
    elif operation == "swap":
        ids = [arguments.get("tournament_a_id"), arguments.get("tournament_b_id")]
    elif operation == "remove":
        ids = list(arguments.get("tournament_ids") or [])
    else:
        ids = [arguments.get("tournament_id")]
    return sorted({str(item) for item in ids if item})


def _replace(service, **kwargs: Any) -> dict[str, Any]:
    return service.replace_participant(**kwargs)


def _swap(service, **kwargs: Any) -> dict[str, Any]:
    return service.swap_participants(**kwargs)


def _move(service, **kwargs: Any) -> dict[str, Any]:
    # Read the before-state first and use it only if the move was computed against the
    # same revision. A commit between the reads leaves booked reality unevaluated.
    snapshot = service.load(kwargs["season"])
    result = service.move_tournament(**kwargs)
    attach_move_booked_fairness(snapshot, result, kwargs["tournament_id"])
    return result


def _remove(service, **kwargs: Any) -> dict[str, Any]:
    return service.remove_participant(**kwargs)


def _batch(service, **kwargs: Any) -> dict[str, Any]:
    return batch_maintenance(service, **kwargs)


def _repair(
    service,
    *,
    season: str,
    dry_run: bool,
    option_id: str,
    expected_revision: str,
    finding_id: str | None = None,
    dimensions: tuple[str, ...] | None = None,
    placement_exceptions: Sequence[Mapping[str, Any]] | None = None,
    accept_regressions: Any = (),
    regression_reason: str | None = None,
    as_of: str | None = None,
    **_context: Any,
) -> dict[str, Any]:
    # The repair option is re-derived from the canonical plan by the repair
    # owner. Verification problem and request context are not inputs here.
    from tournament_scheduler.repair.apply import apply_repair, apply_repair_to_plan
    from tournament_scheduler.repair.dispatch import DEFAULT_DIMENSIONS
    from tournament_scheduler.repair.host_team_missing import search_dimensions_from_option_id
    from tournament_scheduler.season.maintenance_context import (
        SeasonMaintenanceError,
        load_maintenance_context,
    )

    as_of = as_of or date.today().isoformat()
    options: dict[str, Any] = {}
    if dimensions:
        options["dimensions"] = tuple(dimensions)
    try:
        result = apply_repair(
            season,
            option_id,
            expected_revision,
            root=str(service.store.root),
            dry_run=dry_run,
            finding_id=finding_id,
            placement_exceptions=placement_exceptions,
            accept_regressions=accept_regressions,
            regression_reason=regression_reason,
            as_of=as_of,
            **options,
        )
    except SeasonMaintenanceError as exc:
        return {"ok": False, "reason": "unknown_or_stale_finding", "message": str(exc)}
    # Reproduce the candidate the writer would build, so rejected repairs also
    # report which teams they would move. Gates are not re-run here.
    # The same maintenance context the writer loads, so the candidate matches.
    schedule, decisions, plan, problem = load_maintenance_context(
        season, root=str(service.store.root), as_of=as_of
    )
    recovered = search_dimensions_from_option_id(option_id)
    candidate: Any = None
    try:
        opt_ins = reproduction_opt_ins(result.get("operational_acceptability") or {"added_by_category": {}})
        reproduction = apply_repair_to_plan(
            plan,
            problem,
            option_id,
            finding_id=finding_id,
            dimensions=recovered or tuple(dimensions or DEFAULT_DIMENSIONS),
            allow_manual_placement=opt_ins["allow_manual_placement"],
            allow_host_confirmation=opt_ins["allow_host_confirmation"],
            decisions=decisions,
        )
        if reproduction.get("ok"):
            candidate = reproduction.get("candidate")
    except (SeasonMaintenanceError, SeasonStateError, KeyError, ValueError):
        pass
    if isinstance(candidate, Mapping):
        result.update(repair_team_consequences(plan, candidate, problem, decisions))
    return result


_DISPATCH: dict[str, Callable[..., dict[str, Any]]] = {
    "replace": _replace,
    "swap": _swap,
    "move": _move,
    "remove": _remove,
    "batch": _batch,
    "repair": _repair,
}
