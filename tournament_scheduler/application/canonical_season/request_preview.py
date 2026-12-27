"""Show what a new request would affect, before anyone accepts it.

Recording a request is a decision that every later change must respect. This answers the
question that comes first: which planned tournaments break it today? It uses the same
definition check and the same verifier as a recorded request, and writes nothing.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.request_constraints import (
    MINIMUM_GAP,
    OPPONENT_AVOIDANCE,
    RINK_CLOSED,
    TEAM_UNAVAILABLE,
    RequestConstraintError,
    active_request_constraints,
    constraint_violations,
    validate_and_normalize,
)
from tournament_scheduler.season.state import canonical_state_revision

from .move_target import resolve_arena
from .season_window import require_within_season

#: Requests that a plan either satisfies or breaks. A preference has no such answer.
PREVIEWABLE_TYPES = (TEAM_UNAVAILABLE, MINIMUM_GAP, OPPONENT_AVOIDANCE, RINK_CLOSED)
_MEANING = ("type", "teams", "date_from", "date_to", "min_days", "arena")
_PLACEMENT = ("date", "start_time", "arena", "host_club", "age_group")


def preview_request(
    service: Any,
    *,
    season: str,
    type: str,
    teams: Sequence[Mapping[str, Any]] = (),
    date_from: str | None = None,
    date_to: str | None = None,
    min_days: int | None = None,
    arena: str | None = None,
) -> dict[str, Any]:
    if type not in PREVIEWABLE_TYPES:
        raise SeasonStateError(f"Unsupported request type {type!r}; expected one of {', '.join(PREVIEWABLE_TYPES)}")
    snapshot = service.load(season)
    plan = snapshot.schedule.get("plan") or {}
    try:
        request = validate_and_normalize(
            {"type": type, "request_id": "preview", "teams": [dict(team) for team in teams],
             "date_from": date_from, "date_to": date_to, "min_days": min_days,
             "arena": resolve_arena(arena, plan) if arena else None}, plan)
    except RequestConstraintError as exc:
        raise SeasonStateError(str(exc)) from exc
    require_within_season(snapshot.schedule, request["date_from"], request["date_to"], "request")
    meaning = {field: request.get(field) for field in _MEANING}
    violations = constraint_violations(plan, request)
    placements = {str(t.get("id")): t for t in plan.get("tournaments") or []}
    return {
        "season": season,
        "revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
        "request": meaning,
        "already_recorded": any(
            meaning == {field: recorded.get(field) for field in _MEANING}
            for recorded in active_request_constraints(snapshot.decisions)
        ),
        "satisfied": not violations,
        "conflicts": [
            {
                "message": violation["message"],
                "tournaments": [
                    {"id": tournament_id, **{field: placements[tournament_id].get(field) for field in _PLACEMENT}}
                    for tournament_id in violation.get("tournament_ids") or [violation["tournament_id"]]
                ],
            }
            for violation in violations
        ],
    }
