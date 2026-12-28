"""Which hosting findings a published season has already settled.

The hosting shares are worked out from the registered teams every time. When a
team joins or retires after publication, the shares shift although no host has
changed, and the clubs have already booked the published plan. Two things are
therefore not open work in a published season:

* a club without a home tournament in an age group where all its teams joined late
  and it hosted none when published;
* a club above its share, in an age group where teams joined or retired, that hosts
  no more than it did when published.

A club that lost its home tournament, or was given one more, is still open.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, MutableMapping

from tournament_scheduler.hosting.representation import clubs_represent_same_club
from tournament_scheduler.hosting.responsibility import RESPONSIBILITY_TRANSFER_CODE
from tournament_scheduler.participation.targets import LATE_ENTRY_KEY
from tournament_scheduler.participation.withdrawals import eligible_hosting_teams
from tournament_scheduler.publication.baseline import active_baseline, baseline_projection, is_published_sealed

HOSTING_SETTLED_KEY = "settled_in_published_season"
LATE_REGISTRATION = "late_registration"
HOSTS_AS_PUBLISHED = "hosts_as_published"


def mark_settled_hosting(
    findings: Iterable[MutableMapping[str, Any]],
    *,
    plan: Mapping[str, Any],
    problem: Mapping[str, Any],
    decisions: Mapping[str, Any] | None,
) -> None:
    """Mark the hosting findings that publication has settled, in place."""

    baseline = active_baseline(decisions)
    if not is_published_sealed(decisions) or not baseline:
        return
    late = _late_only_groups(problem)
    changed = _changed_age_groups(problem)
    published = list(baseline_projection(baseline).values())
    current = list(plan.get("tournaments") or [])
    for finding in findings:
        key = (str(finding.get("club") or ""), str(finding.get("age_group") or ""))
        code = finding.get("code")
        if code == "unresolved_hosting_obligation" and key in late and not _hosted(published, *key):
            finding[HOSTING_SETTLED_KEY] = LATE_REGISTRATION
        elif (
            code == RESPONSIBILITY_TRANSFER_CODE
            and key[1] in changed
            and _hosted(current, *key) <= _hosted(published, *key)
        ):
            finding[HOSTING_SETTLED_KEY] = HOSTS_AS_PUBLISHED


def _late_only_groups(problem: Mapping[str, Any]) -> set[tuple[str, str]]:
    """Club and age group pairs where every eligible team joined mid-season."""

    late: set[tuple[str, str]] = set()
    from_the_start: set[tuple[str, str]] = set()
    for team in eligible_hosting_teams(problem):
        key = (str(team.get("club") or ""), str(team.get("age_group") or ""))
        (late if team.get(LATE_ENTRY_KEY) else from_the_start).add(key)
    return late - from_the_start


def _changed_age_groups(problem: Mapping[str, Any]) -> set[str]:
    """Age groups where a team joined late or retired, so that the shares shifted."""

    registered = [team for team in problem.get("teams") or [] if isinstance(team, Mapping)]
    eligible = eligible_hosting_teams(problem)
    sizes = Counter(str(team.get("age_group") or "") for team in registered)
    sizes.subtract(str(team.get("age_group") or "") for team in eligible)
    joined = {str(team.get("age_group") or "") for team in registered if team.get(LATE_ENTRY_KEY)}
    return joined | {group for group, retired in sizes.items() if retired}


def _hosted(tournaments: Iterable[Mapping[str, Any]], club: str, age_group: str) -> int:
    """Home tournaments in the age group; a joint registration counts those of each of its clubs."""

    return sum(
        1
        for row in tournaments
        if not row.get("cancelled")
        and str(row.get("age_group") or "") == age_group
        and clubs_represent_same_club(str(row.get("host_club") or ""), club)
    )


__all__ = ["HOSTING_SETTLED_KEY", "HOSTS_AS_PUBLISHED", "LATE_REGISTRATION", "mark_settled_hosting"]
