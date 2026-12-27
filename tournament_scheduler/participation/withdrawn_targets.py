"""What a team that has left its age group still needs: nothing more.

A durable withdrawal keeps the team registered as provenance, so its configured target would
otherwise stay open for the rest of the season and ask for tournaments nobody will play.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tournament_scheduler.participation.withdrawals import SCOPE_AGE_GROUP, withdrawn_ineligible_entries


def teams_that_left(problem: Mapping[str, Any] | None) -> frozenset[tuple[str, str, str]]:
    """Teams with an active withdrawal from the whole age group."""
    return frozenset(
        (str(entry.get("club") or ""), str(entry.get("label") or ""), str(entry.get("age_group") or ""))
        for entry in withdrawn_ineligible_entries(problem)
        if entry.get("scope") == SCOPE_AGE_GROUP
    )


def remaining_target(target: int | None, actual: int) -> int | None:
    """The target of a team that has left: never more than it already played."""
    return None if target is None else min(target, actual)


__all__ = ["remaining_target", "teams_that_left"]
