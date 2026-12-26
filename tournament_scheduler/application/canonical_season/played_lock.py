"""Keep what has been played: a write may not rewrite a tournament dated before today.

Every canonical write passes :func:`refuse_played_changes`. Previews add the same
violations with :func:`with_played_lock`, so a preview gives the verdict of its write.
An operator corrects a recorded result through ``season batch`` with an explicit reason.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.completed_tournaments import played_tournament_changes

CORRECTION_HINT = "to correct what was recorded, use season batch with --played-correction '<reason>'"


def current_day() -> date:
    """The day of the write. The lock takes no other day, so no option can switch it off."""

    return date.today()


def played_changes(before_plan: Mapping[str, Any], after_plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the played tournaments that differ between the two plans, as of today."""

    if before_plan == after_plan:
        return []
    return played_tournament_changes(before_plan, after_plan, current_day())


def with_played_lock(
    result: dict[str, Any], before_plan: Mapping[str, Any], after_plan: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the verification *result* with every rewrite of a played tournament as a violation."""

    changes = played_changes(before_plan, after_plan)
    if not changes:
        return result
    changes = [{**item, "message": f"{item['message']}; {CORRECTION_HINT}"} for item in changes]
    locked = {**result, "ok": False, "violations": [*(result.get("violations") or []), *changes]}
    classification = result.get("violation_classification")
    if classification:
        # Previews explain a refusal from these two lists.
        locked["violation_classification"] = {
            **classification,
            **{key: [*(classification.get(key) or []), *changes] for key in ("introduced", "blocking")},
        }
    return locked


def refuse_played_changes(service: Any, season: str, schedule: Mapping[str, Any]) -> None:
    """Refuse a commit that rewrites a played tournament of the stored season."""

    if not service.store.has_state(season):
        return  # The first promotion has nothing to protect.
    changes = played_changes(service.store.load(season).schedule.get("plan") or {}, schedule.get("plan") or {})
    if changes:
        messages = "; ".join(item["message"] for item in changes)
        raise SeasonStateError(f"Refusing canonical commit: {messages}; {CORRECTION_HINT}")


__all__ = ["CORRECTION_HINT", "current_day", "played_changes", "refuse_played_changes", "with_played_lock"]
