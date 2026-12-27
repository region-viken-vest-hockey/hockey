"""The withdrawal and absence records that the removals of one batch create."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.participation.withdrawals import (
    SCOPE_TOURNAMENT,
    build_withdrawal_records,
    effective_from_for_tournaments,
)


def batch_withdrawal_records(
    removals: Iterable[Mapping[str, Any]], plan: Mapping[str, Any], **provenance: Any
) -> list[dict[str, Any]]:
    """One record for each team that left the age group, and one for each team that is only absent.

    A team that left stays away from its earliest removal onwards; the tournaments are provenance.
    An absence covers its own tournaments and nothing else, on whichever day they are played.
    """

    grouped: dict[tuple[str, ...], set[str]] = {}
    for removal in removals:
        kind = "left" if removal["reconcile_withdrawal"] else "absent" if removal["absent"] else ""
        if kind:
            team = removal["removed_team"]
            key = (kind, team["club"], team["label"], team["age_group"])
            grouped.setdefault(key, set()).add(str(removal["tournament_id"]))
    records: list[dict[str, Any]] = []
    for (kind, club, label, age_group), ids in sorted(grouped.items()):
        extent = (
            {"scope": SCOPE_TOURNAMENT}
            if kind == "absent"
            else {"effective_from": effective_from_for_tournaments(plan, sorted(ids))}
        )
        records += build_withdrawal_records(
            team={"club": club, "label": label, "age_group": age_group}, tournament_ids=sorted(ids), **provenance, **extent
        )
    return records


__all__ = ["batch_withdrawal_records"]
