"""Which clubs one publication's changes concern, and which of their teams.

Takes the change list from :mod:`tournament_scheduler.publication.public_changes`
and the published projections on both sides. Nothing is compared again here.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.publication.baseline import participant_parts

# A change that touches none of these gives a club nothing to act on.
_ACTIONABLE_FACTS = frozenset({"date", "start_time", "end_time", "arena", "host_club", "age_group"})

# Club events after which the club has nothing left to turn up to.
OVER_FOR_CLUB = frozenset({"cancelled", "removed", "left"})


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


def _club_event(event: str, was_in: bool, is_in: bool) -> str | None:
    """What the change means for one club, or ``None`` when it means nothing.

    *was_in* and *is_in* say whether the club played or hosted on each side.
    """

    if event in ("cancelled", "removed"):
        return event if was_in else None
    if event in ("added", "restored"):
        if not is_in:
            return None
        return event if was_in or event == "added" else "added"
    if was_in and is_in:
        return "changed"
    return "added" if is_in else "left"


def changes_by_club(
    changes: Mapping[str, Any],
    *,
    before: Mapping[str, Mapping[str, Any]],
    after: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Group the change list by every club that plays or hosts on either side.

    Each entry holds the public change ``item`` and what it means for that club:

    - ``event``: the item's event, except that a club joining an existing
      tournament sees it as ``added``, and one with no part left in it as ``left``;
    - ``teams``: its teams, on the old side when the tournament is over for the club;
    - ``joined`` and ``left``: its teams that changed in a tournament it stays in;
    - ``host`` and ``was_host``: whether it hosts now, and whether it did before.
    """

    clubs: dict[str, list[dict[str, Any]]] = {}
    for item in changes.get("items") or []:
        old = before.get(item["tournament_id"]) or {}
        new = after.get(item["tournament_id"]) or {}
        if not _concerns_clubs(item, old, new):
            continue
        old_teams, new_teams = _teams_by_club(old), _teams_by_club(new)
        old_host, new_host = str(old.get("host_club") or ""), str(new.get("host_club") or "")
        for club in sorted({old_host, new_host, *old_teams, *new_teams} - {""}):
            was, now = old_teams.get(club, set()), new_teams.get(club, set())
            event = _club_event(item["event"], bool(was) or club == old_host, bool(now) or club == new_host)
            if event is None:
                continue
            over = event in OVER_FOR_CLUB
            clubs.setdefault(club, []).append(
                {
                    "item": item,
                    "event": event,
                    "teams": sorted(was if over else now),
                    "joined": sorted(now - was) if event == "changed" else [],
                    "left": sorted(was - now) if event == "changed" else [],
                    "host": club == new_host,
                    "was_host": club == old_host,
                }
            )
    return dict(sorted(clubs.items()))


__all__ = ["OVER_FOR_CLUB", "changes_by_club"]
