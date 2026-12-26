"""Canonical boundary for scoped placement exceptions.

Move, batch and repair apply share this adapter: it evaluates the scoped rule
against the loaded revision, words one refusal that carries the exact text to
pass back, and stores accepted exceptions with the same atomic decision write.
"""

from __future__ import annotations

from typing import Any, Collection, Iterable, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.acceptability import (
    HOST_CONFIRMATION_CATEGORIES,
    MANUAL_WORK_CATEGORIES,
    check_operational_acceptability,
    required_opt_in_flags,
)
from tournament_scheduler.season.placement_exceptions import PlacementExceptionError, append_exception_records
from tournament_scheduler.season.scoped_acceptability import check_scoped_acceptability

from .shared import _now_iso, _operator_identity


def evaluate_scoped_placement(
    before_plan: Mapping[str, Any],
    before_verification: Mapping[str, Any],
    after_plan: Mapping[str, Any],
    after_verification: Mapping[str, Any],
    *,
    problem: Mapping[str, Any] | None,
    revision: str,
    supplied: Iterable[Mapping[str, Any]] | None = None,
    decisions: Mapping[str, Any] | None = None,
    actor: str | None = None,
    request_id: str | None = None,
    created: Collection[str] = (),
) -> dict[str, Any]:
    """Evaluate the scoped rule; a malformed exception refuses before any write."""

    try:
        return check_scoped_acceptability(
            before_plan,
            before_verification,
            after_plan,
            after_verification,
            problem=problem,
            revision=revision,
            supplied=supplied or (),
            decisions=decisions,
            actor=_operator_identity(actor),
            request_id=str(request_id or ""),
            now=_now_iso(),
            created=created,
        )
    except PlacementExceptionError as exc:
        raise SeasonStateError(f"Refusing placement exception: {exc}") from exc


def refusal_messages(acceptability: Mapping[str, Any]) -> str:
    """Return the reasons plus the exact scoped authorization that would be needed."""

    messages = "; ".join(str(item.get("message")) for item in acceptability["regressions"])
    needed = acceptability.get("required_placement_exceptions")
    if not needed:
        return messages
    options = " ".join(f"--placement-exception '{item['exception']}'" for item in needed)
    return (
        f"{messages}; only an operator decision for exactly this placement can authorize it: {options} "
        "--placement-exception-reason '<why>' --placement-exception-source '<who or what confirmed it>'"
    )


def require_acceptable_candidate(
    before_plan: Mapping[str, Any],
    before_verification: Mapping[str, Any],
    candidate: Mapping[str, Any],
    verification: Mapping[str, Any],
    *,
    scoped: bool,
    problem: Mapping[str, Any] | None,
    revision: str,
    placement_exceptions: Iterable[Mapping[str, Any]] | None,
    actor: str | None,
    allow_manual_placement: bool,
    allow_host_confirmation: bool,
) -> dict[str, Any]:
    """Refuse a whole candidate that newly introduces operational work.

    ``scoped`` selects published-season maintenance, where only the exceptions
    named in this operation count and the planning opt-ins mean nothing.
    """

    if scoped:
        verdict = evaluate_scoped_placement(
            before_plan,
            before_verification,
            candidate,
            verification,
            problem=problem,
            revision=revision,
            supplied=placement_exceptions,
            actor=actor,
        )
        messages = refusal_messages(verdict)
    else:
        verdict = check_operational_acceptability(
            before_plan,
            before_verification,
            candidate,
            verification,
            allow_manual_placement=allow_manual_placement,
            allow_host_confirmation=allow_host_confirmation,
        )
        messages = "; ".join(str(item.get("message")) for item in verdict["regressions"])
        flags = ", ".join(required_opt_in_flags(verdict))
        messages += f"; pass {flags} only for an explicit provisional placement" if flags else ""
    if not verdict["ok"]:
        raise SeasonStateError(
            f"Refusing canonical apply: candidate newly introduces operational placement work: {messages}"
        )
    return verdict


def reproduction_opt_ins(acceptability: Mapping[str, Any]) -> dict[str, bool]:
    """Planning opt-ins that let the typed operation re-create an authorized candidate.

    They carry no permission: the apply boundary re-checks the scoped exceptions
    on the reproduced candidate. They only name the categories already authorized.
    """

    added = set(acceptability["added_by_category"])
    return {
        "allow_manual_placement": bool(added & set(MANUAL_WORK_CATEGORIES)),
        "allow_host_confirmation": bool(added & set(HOST_CONFIRMATION_CATEGORIES)),
    }


def record_placement_exceptions(decisions: dict[str, Any], acceptability: Mapping[str, Any]) -> dict[str, Any]:
    """Store the exceptions an accepted operation used and return its history details."""

    records = acceptability.get("placement_exceptions") or []
    if not records:
        return {}
    append_exception_records(decisions, records)
    return {"placement_exceptions": [dict(record) for record in records]}


__all__ = [
    "evaluate_scoped_placement",
    "record_placement_exceptions",
    "refusal_messages",
    "reproduction_opt_ins",
    "require_acceptable_candidate",
]
