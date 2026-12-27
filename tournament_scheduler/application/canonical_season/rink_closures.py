"""Record that a rink is closed for some days, and list the tournaments that this hits.

A closed rink is a fact about the rink. Recording it as an unavailable team would keep the team
out of tournaments elsewhere, and a banned date would stop every other rink that day.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.request_constraints import (
    RINK_CLOSED,
    active_request_constraints,
    request_constraint_records,
)

from . import played_lock
from .constraints import add_request_constraint
from .request_preview import preview_request


def close_rink(
    service: Any,
    *,
    season: str,
    arena: str,
    date_from: str,
    date_to: str | None = None,
    reason: str,
    actor: str | None = None,
    request_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record the closure, or only show what it hits. The tournaments themselves are not changed.

    It counts from today on: nobody can move or cancel a tournament that has been played.
    """

    if not (reason := reason.strip()):
        raise SeasonStateError("Say why the rink is closed, so that it can be explained later")
    preview = preview_request(
        service, season=season, type=RINK_CLOSED, arena=arena, date_from=date_from, date_to=date_to
    )
    today = played_lock.current_day().isoformat()
    if preview["request"]["date_from"] < today:
        preview = preview_request(
            service, season=season, type=RINK_CLOSED, arena=arena, date_from=today, date_to=date_to
        )
    request = preview["request"]
    decisions = service.load(season).decisions
    earlier = next((record for record in active_request_constraints(decisions) if _covers(record, request)), None)
    result = {
        **preview,
        "reason": reason if earlier is None else str(earlier.get("note") or ""),
        "already_recorded": earlier is not None,
        "recorded": False,
        "constraint_id": earlier["id"] if earlier else None,
    }
    if dry_run or earlier:
        return result
    request_id = request_id or f"rink-closed:{request['arena']}:{request['date_from']}:{request['date_to']}"
    # A closure that was taken back stays in the records, so the same days need a new name.
    records = request_constraint_records(decisions, include_released=True)
    times = sum(str(record.get("request_id") or "").partition("#")[0] == request_id for record in records)
    recorded = add_request_constraint(
        service,
        season=season,
        type=RINK_CLOSED,
        request_id=f"{request_id}#{times + 1}" if times else request_id,
        arena=request["arena"],
        date_from=request["date_from"],
        date_to=request["date_to"],
        actor=actor,
        note=reason,
    )
    return {
        **result,
        "recorded": True,
        "constraint_id": recorded["constraint"]["id"],
        "revision": recorded["canonical_state_revision"],
    }


def _covers(record: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """Is this rink already recorded as closed on all the days asked for?"""

    return (
        record.get("type") == RINK_CLOSED
        and record.get("arena") == request["arena"]
        and str(record["date_from"]) <= request["date_from"]
        and str(record["date_to"]) >= request["date_to"]
    )


__all__ = ["close_rink"]
