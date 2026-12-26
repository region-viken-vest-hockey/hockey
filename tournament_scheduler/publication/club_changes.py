"""Which clubs one publication's changes concern, and which of their teams.

Takes the change list from :mod:`tournament_scheduler.publication.public_changes`
and the published projections on both sides. Nothing is compared again here.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.publication.baseline import participant_parts

# A change that touches none of these gives a club nothing to act on.
_ACTIONABLE_FACTS = frozenset({"date", "start_time", "end_time", "arena", "host_club", "age_group"})


def _teams_by_club(entry: Mapping[str, Any]) -> dict[str, set[str]]:
    teams: dict[str, set[str]] = {}
    for key in entry.get("participants") or []:
        club, label, _age_group = participant_parts(str(key))
        if club:
            teams.setdefault(club, set()).add(label or club)
    return teams


def _concerns_clubs(item: Mapping[str, Any], before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    if item["event"] in ("added", "restored"):
        return not after.get("cancelled")
    if item["event"] == "removed":
        return not before.get("cancelled")
    if item["event"] == "cancelled":
        return True
    # Edits to a tournament that was, and still is, cancelled concern nobody.
    if after.get("cancelled"):
        return False
    participants = item.get("participants") or {}
    return bool(
        _ACTIONABLE_FACTS & set(item.get("changed_facts") or [])
        or participants.get("joined")
        or participants.get("left")
    )


def changes_by_club(
    changes: Mapping[str, Any],
    *,
    before: Mapping[str, Mapping[str, Any]],
    after: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Group the change list by every host and participating club on either side.

    Each entry holds the public change ``item`` and the club's own teams: those
    playing now or, for a cancelled or removed tournament, those that would have
    played (``teams``), and those that joined or left (``joined``, ``left``).
    """

    clubs: dict[str, list[dict[str, Any]]] = {}
    for item in changes.get("items") or []:
        old = before.get(item["tournament_id"]) or {}
        new = after.get(item["tournament_id"]) or {}
        if not _concerns_clubs(item, old, new):
            continue
        old_teams, new_teams = _teams_by_club(old), _teams_by_club(new)
        hosts = {str(side.get("host_club") or "") for side in (old, new)} - {""}
        for club in sorted(hosts | set(old_teams) | set(new_teams)):
            was, now = old_teams.get(club, set()), new_teams.get(club, set())
            called_off = item["event"] in ("cancelled", "removed")
            clubs.setdefault(club, []).append(
                {
                    "item": item,
                    "hosts": club in hosts,
                    "teams": sorted((was | now) if called_off else now),
                    "joined": sorted(now - was) if item["event"] == "changed" else [],
                    "left": sorted(was - now) if item["event"] == "changed" else [],
                }
            )
    return dict(sorted(clubs.items()))


__all__ = ["changes_by_club"]
