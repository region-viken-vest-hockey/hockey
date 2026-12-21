"""Read-only ranking of the tournaments where one team could take a place.

The inverse of ``replacement_candidates``: instead of ranking incoming teams for
one slot, rank (tournament, displaced participant) pairs for one incoming team.
Legality is never re-derived here; every pair is evaluated through the same
replacement dry-run gates the mutation uses (locks, request constraints,
hosting, hard verification, booked-reality consequences for the displaced and
added team).
"""

from __future__ import annotations

from datetime import date as _date
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.targets import resolve_season_target
from tournament_scheduler.season.state import canonical_state_revision

from .replacement import replace_participant
from .shared import _resolve_plan_problem


def _identity(team: Mapping[str, Any], age_group: str) -> tuple[str, str, str]:
    return (
        str(team.get("club") or ""),
        str(team.get("label") or ""),
        str(team.get("age_group") or age_group),
    )


def team_slot_candidates(
    service,
    *,
    season: str,
    team_label: str,
    club: str | None = None,
    today: str | None = None,
    legal_only: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Rank tournaments (and the participant each would displace) for ``team_label``.

    Only non-cancelled tournaments dated on/after ``today`` in the team's age
    group are considered; past tournaments are history. Pairs where the team
    already plays that tournament or another one on the same date are blocked
    deterministically. ``vacancies`` lists tournaments with fewer participants
    than the largest roster in the age group (for example when a club dropped
    one of two teams), which a replacement cannot fill but an operator may.
    """

    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    plan = schedule.get("plan") or {}
    problem = _resolve_plan_problem(schedule, None, decisions) or {}
    registered = [
        team
        for team in problem.get("teams") or []
        if isinstance(team, Mapping)
        and str(team.get("label") or "") == team_label
        and (club is None or str(team.get("club") or "") == club)
    ]
    if not registered:
        raise SeasonStateError(f"Team {team_label!r} is not in the registered team pool for season {season}")
    if len(registered) > 1:
        raise SeasonStateError(f"Team label {team_label!r} is ambiguous; pass --club")
    team = registered[0]
    age_group = str(team.get("age_group") or "")
    identity = _identity(team, age_group)
    cutoff = str(today or _date.today().isoformat())

    tournaments = [
        t for t in plan.get("tournaments") or [] if str(t.get("age_group") or "") == age_group and not t.get("cancelled")
    ]
    counts: dict[tuple[str, str, str], int] = {}
    dates_of_team: dict[str, str] = {}
    for tournament in tournaments:
        for participant in tournament.get("teams") or []:
            ident = _identity(participant, age_group)
            counts[ident] = counts.get(ident, 0) + 1
            if ident == identity:
                dates_of_team[str(tournament.get("id") or "")] = str(tournament.get("date") or "")
    team_dates = set(dates_of_team.values())
    largest = max((len(t.get("teams") or []) for t in tournaments), default=0)

    pairs: list[dict[str, Any]] = []
    vacancies: list[dict[str, Any]] = []
    for tournament in sorted(tournaments, key=lambda t: (str(t.get("date") or ""), str(t.get("id") or ""))):
        tournament_id = str(tournament.get("id") or "")
        tournament_date = str(tournament.get("date") or "")
        if tournament_date < cutoff:
            continue
        participants = [p for p in tournament.get("teams") or [] if not p.get("guest")]
        if len(participants) < largest:
            vacancies.append({"tournament_id": tournament_id, "date": tournament_date, "open_places": largest - len(participants)})
        for participant in participants:
            displaced = _identity(participant, age_group)
            pair: dict[str, Any] = {
                "tournament_id": tournament_id,
                "date": tournament_date,
                "displaced_team": {"club": displaced[0], "label": displaced[1], "age_group": displaced[2]},
                "displaced_participations": counts.get(displaced, 0),
                "displaced_target": resolve_season_target(displaced, problem),
            }
            if displaced == identity or tournament_id in dates_of_team:
                reason = "already_participant"
            elif tournament_date in team_dates:
                reason = "same_date_participation"
            else:
                reason = ""
            if reason:
                pair["verdict"] = {"status": "blocked", "applicable": False, "checks": {}, "blockers": [reason]}
            else:
                try:
                    preview = replace_participant(
                        service,
                        season=season,
                        tournament_id=tournament_id,
                        remove_team_label=displaced[1],
                        add_team_label=team_label,
                        dry_run=True,
                    )
                    pair["verdict"] = preview["verdict"]
                except SeasonStateError as exc:
                    pair["verdict"] = {"status": "blocked", "applicable": False, "checks": {}, "blockers": [str(exc)]}
            pairs.append(pair)

    def surplus(pair: Mapping[str, Any]) -> int:
        target = pair.get("displaced_target")
        return int(pair["displaced_participations"]) - (int(target) if isinstance(target, int) else 0)

    # Legal first; then displace the team with the largest surplus over its own
    # (pro-rated) target, so no already-short team pays for the newcomer.
    pairs.sort(key=lambda p: (not p["verdict"].get("applicable"), -surplus(p), p["date"], p["tournament_id"]))
    if legal_only:
        pairs = [p for p in pairs if p["verdict"].get("applicable")]
    if limit is not None and limit >= 0:
        pairs = pairs[:limit]
    for rank, pair in enumerate(pairs, 1):
        pair["rank"] = rank
        pair["displaced_surplus"] = surplus(pair)
    return {
        "season": season,
        "canonical_state_revision": canonical_state_revision(schedule, decisions),
        "team": {"club": identity[0], "label": identity[1], "age_group": identity[2]},
        "considered_from": cutoff,
        "team_participations": counts.get(identity, 0),
        "team_target": resolve_season_target(identity, problem),
        "vacancies": vacancies,
        "candidate_count": len(pairs),
        "candidates": pairs,
    }


__all__ = ["team_slot_candidates"]
