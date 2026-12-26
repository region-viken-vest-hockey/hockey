"""Keep what has been played: a write may not rewrite a tournament dated before today.

Every canonical write passes :func:`refuse_played_changes`. Previews add the same
violations with :func:`with_played_lock`, so a preview gives the verdict of its write.
An operator corrects a recorded result through ``season batch`` with an explicit reason.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Collection, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.completed_tournaments import PLAYED_FACTS, played_tournament_changes
from tournament_scheduler.utils.local_time import OSLO_TZ

CORRECTION_HINT = "to correct what was recorded, use season batch with --played-correction '<reason>'"

# What a write may change about a played tournament. Everything else stays locked.
OPERATOR_CORRECTION = PLAYED_FACTS
CONFIRMED_START = ("start_time",)  # A club confirms when the booked ice started that day.
NEW_TEAM_NAME = ("participants",)  # The same teams played under their earlier name.
NEW_ARENA_SPELLING = ("arena",)


def current_day() -> date:
    """The Norwegian day of the write. The lock takes no other day, so no option can switch it off."""

    return datetime.now(OSLO_TZ).date()


def played_changes(
    before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], may_change: Collection[str] = ()
) -> list[dict[str, Any]]:
    """Return the played tournaments that differ between the two plans, as of today."""

    if before_plan == after_plan:
        return []
    return played_tournament_changes(before_plan, after_plan, current_day(), may_change=may_change)


def with_played_lock(
    result: dict[str, Any], before_plan: Mapping[str, Any], after_plan: Mapping[str, Any],
    may_change: Collection[str] = (),
) -> dict[str, Any]:
    """Return the verification *result* with every rewrite of a played tournament as a violation."""

    changes = played_changes(before_plan, after_plan, may_change)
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


def require_played_unchanged(
    before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], may_change: Collection[str] = ()
) -> None:
    """Refuse, in a preview and in its write alike, to rewrite a played tournament."""

    changes = played_changes(before_plan, after_plan, may_change)
    if changes:
        messages = "; ".join(item["message"] for item in changes)
        raise SeasonStateError(f"Refusing canonical change: {messages}; {CORRECTION_HINT}")


def refuse_played_changes(
    service: Any, season: str, schedule: Mapping[str, Any], may_change: Collection[str] = ()
) -> None:
    """Refuse a commit that rewrites a played tournament of the stored season."""

    if not service.store.has_state(season):
        return  # The first promotion has nothing to protect.
    stored = service.store.load(season).schedule
    require_played_unchanged(stored.get("plan") or {}, schedule.get("plan") or {}, may_change)


__all__ = [
    "CONFIRMED_START",
    "CORRECTION_HINT",
    "NEW_ARENA_SPELLING",
    "NEW_TEAM_NAME",
    "OPERATOR_CORRECTION",
    "current_day",
    "played_changes",
    "refuse_played_changes",
    "require_played_unchanged",
    "with_played_lock",
]
