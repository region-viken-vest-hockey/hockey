"""Keep what has been played: a write may not rewrite a tournament dated before today.

Every canonical write passes :func:`refuse_played_changes`. Previews add the same
violations with :func:`with_played_lock`, so a preview gives the verdict of its write.
An operator corrects a recorded result through ``season batch`` with an explicit reason.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Collection, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot, SeasonStateError
from tournament_scheduler.season.completed_tournaments import PLAYED_FACTS, played_tournament_changes
from tournament_scheduler.season.ice_time_overrides import project_overrides_into_problem
from tournament_scheduler.utils.local_time import OSLO_TZ

CORRECTION_HINT = "to correct what was recorded, use season batch with --played-correction '<reason>'"
LENGTH_HINT = "to correct when it ended, use season booking-set with --stated-start and --stated-end"

# What a write may change about a played tournament. Everything else stays locked.
OPERATOR_CORRECTION = PLAYED_FACTS
CONFIRMED_TIME = ("start_time", "duration_minutes")  # A club confirms when the booked ice started and ended.
NEW_TEAM_NAME = ("participants",)  # The same teams played under their earlier name.
NEW_ARENA_SPELLING = ("arena",)
NEW_ICE_TIME_MEANING = ("duration_minutes",)  # The stored configuration is read in another way for the whole season.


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

    _refuse(played_changes(before_plan, after_plan, may_change))


def refuse_played_changes(
    service: Any, snapshot: CanonicalSeasonSnapshot, may_change: Collection[str] = ()
) -> None:
    """Refuse a commit that rewrites a played tournament of the stored season."""

    if not service.store.has_state(snapshot.season):
        return  # The first promotion has nothing to protect.
    stored = service.store.load(snapshot.season)
    before_plan, after_plan = stored.schedule.get("plan") or {}, snapshot.schedule.get("plan") or {}
    before_problem, after_problem = _ice_times(stored), _ice_times(snapshot)
    if before_plan == after_plan and before_problem == after_problem:
        return
    _refuse(
        played_tournament_changes(
            before_plan, after_plan, current_day(), may_change=may_change,
            before_problem=before_problem, after_problem=after_problem,
        )
    )


def _ice_times(snapshot: CanonicalSeasonSnapshot) -> dict[str, Any]:
    """Return the part of the planning problem that decides how long each tournament lasts."""

    context = snapshot.schedule.get("verification_context") or {}
    ice_times = (context.get("problem") or {}).get("ice_time_minutes") or {}
    return project_overrides_into_problem({"ice_time_minutes": ice_times}, snapshot.decisions)


def _refuse(changes: list[dict[str, Any]]) -> None:
    if not changes:
        return
    messages = "; ".join(item["message"] for item in changes)
    only_length = all(item["fields"] == ["duration_minutes"] for item in changes)
    raise SeasonStateError(f"Refusing canonical change: {messages}; {LENGTH_HINT if only_length else CORRECTION_HINT}")


__all__ = [
    "CONFIRMED_TIME",
    "CORRECTION_HINT",
    "NEW_ARENA_SPELLING",
    "NEW_ICE_TIME_MEANING",
    "NEW_TEAM_NAME",
    "OPERATOR_CORRECTION",
    "current_day",
    "played_changes",
    "refuse_played_changes",
    "require_played_unchanged",
    "with_played_lock",
]
