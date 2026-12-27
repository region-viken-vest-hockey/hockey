"""One change to one tournament, in one step with one confirmation.

The preview says what the change does and returns a short code. The same call with that code
writes it. The change is one :func:`batch_maintenance` operation, so every gate applies.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

from .batch import batch_maintenance
from .plain_consequences import other_consequences

_CODE_LENGTH = 8


def confirmed_step(
    service: Any,
    *,
    season: str,
    operation: Mapping[str, Any],
    reason: str,
    confirm: str | None,
    actor: str | None,
    request_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Preview *operation*, or write it when *confirm* is the code from its preview.

    Return the batch report and what every such command tells the operator.
    """

    arguments: dict[str, Any] = {
        "season": season,
        "operations": [dict(operation)],
        "scope": [operation["tournament_id"]],
        "request_id": request_id,
        "actor": actor,
        "note": reason,
        "include_booked_fairness": False,
    }
    report = batch_maintenance(service, dry_run=True, **arguments)
    if report["verdict"]["review"]["required"]:
        # The operator accepts exactly the consequences that the preview shows.
        arguments["accept_reviewed_consequences"] = report["verdict"]["review"]["token"]
        arguments["accept_regression_reason"] = reason
        report = batch_maintenance(service, dry_run=True, **arguments)
    token = str(report["reviewed_token"])
    code = token.rpartition("-")[2][:_CODE_LENGTH]
    outcome = {
        "season": season,
        "reason": reason,
        "can_apply": not report["refused"],
        "blocked_by": blocking_reasons(report),
        "also_worse": other_consequences(report),
        "confirm": None if report["refused"] else code,
        "applied": False,
    }
    if confirm is None:
        return report, outcome
    if report["refused"]:
        raise SeasonStateError(f"This cannot be done now: {'; '.join(outcome['blocked_by'])}")
    if confirm.strip() != code:
        raise SeasonStateError(
            "The confirmation code does not match. The season or what you asked for changed after the preview; "
            "run it again without --confirm and read the new preview"
        )
    applied = batch_maintenance(
        service, expected_revision=report["before_canonical_revision"], expected_token=token, **arguments
    )
    return report, {**outcome, "applied": True, "canonical_state_revision": applied["canonical_state_revision"]}


def blocking_reasons(report: Mapping[str, Any]) -> list[str]:
    """Why the change is refused: each rule it breaks, or the gate when that says it already."""

    if not report["refused"]:
        return []
    rows = [
        *report["verification_result"].get("violations", []),
        *report["lock_violations"],
        *report["change_protection_violations"],
        *report["hosting_responsibility_transfers"],
        *report["request_constraint_regressions"],
    ]
    details = [str(row.get("message") or row.get("code")) for row in rows]
    return list(dict.fromkeys(details or [str(item) for item in report["refusal_reasons"]]))


def tournament_in(plan: Mapping[str, Any], tournament_id: str) -> dict[str, Any]:
    """The named tournament, or a refusal that says it does not exist."""

    for row in plan.get("tournaments") or []:
        if str(row.get("id")) == tournament_id:
            return row
    raise SeasonStateError(f"Unknown tournament {tournament_id}")


def tournament_facts(tournament: Mapping[str, Any]) -> dict[str, str]:
    """When and where the tournament is played, for a person to recognise it."""

    return {key: str(tournament.get(key) or "") for key in ("id", "age_group", "date", "start_time", "arena", "host_club")}


__all__ = ["blocking_reasons", "confirmed_step", "tournament_facts", "tournament_in"]
