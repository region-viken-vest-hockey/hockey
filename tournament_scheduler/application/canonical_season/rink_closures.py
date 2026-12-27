"""Record that a rink is closed for some days, and list the tournaments that this hits.

A closed rink is a fact about the rink. Recording it as an unavailable team would keep the team
out of tournaments elsewhere, and a banned date would stop every other rink that day.
"""

from __future__ import annotations

from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.request_constraints import RINK_CLOSED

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
    """Record the closure, or only show what it hits. The tournaments themselves are not changed."""

    if not (reason := reason.strip()):
        raise SeasonStateError("Say why the rink is closed, so that it can be explained later")
    preview = preview_request(
        service, season=season, type=RINK_CLOSED, arena=arena, date_from=date_from, date_to=date_to
    )
    result = {**preview, "reason": reason, "recorded": False, "constraint_id": None}
    if dry_run:
        return result
    request = preview["request"]
    recorded = add_request_constraint(
        service,
        season=season,
        type=RINK_CLOSED,
        request_id=request_id or f"rink-closed:{request['arena']}:{request['date_from']}:{request['date_to']}",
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


__all__ = ["close_rink"]
