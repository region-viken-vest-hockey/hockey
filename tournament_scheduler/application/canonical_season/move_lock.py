"""Placement-lock handling for a single-tournament move.

A placement lock stops writes, not questions. Apply refuses a locked tournament;
a read-only dry-run evaluates it against the in-memory candidate and labels the
verdict so the operator sees what would need an explicit unapprove first.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

LOCK_LABEL = "would require unapprove first"


def locked_move_details(
    resolved_approval: Mapping[str, Any], *, tournament_id: str, dry_run: bool
) -> dict[str, Any]:
    """Raise for a locked apply; return the preview label details for a locked dry-run."""

    if not resolved_approval["placement_locked"]:
        return {}
    if not dry_run:
        raise SeasonStateError(
            f"Tournament {tournament_id} has an active placement lock and cannot be moved; "
            "unapprove it explicitly first"
        )
    return {"requires_unapprove": True, "placement_lock_label": LOCK_LABEL}


def preview_requires_unapprove(preview: Mapping[str, Any]) -> bool:
    """Whether a canonical move preview was evaluated past a placement lock.

    The preview owns this fact; discovery reads it instead of re-resolving the lock.
    """

    return bool((preview.get("details") or {}).get("requires_unapprove"))
