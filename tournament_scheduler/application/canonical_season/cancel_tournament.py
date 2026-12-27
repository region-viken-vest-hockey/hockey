"""Cancel one tournament for good, in one step with one confirmation.

Nothing else has to be released first: an approval, a lock or an earlier agreed change protects
a tournament from being changed by mistake, not from the operator who cancels it by name.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.change_protections import active_change_protections

from .cancellation import held_back_ids, is_protected
from .confirmed_step import confirmed_step, tournament_facts, tournament_in


def cancel_tournament(
    service: Any,
    *,
    season: str,
    tournament_id: str,
    reason: str,
    confirm: str | None = None,
    actor: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Preview the cancellation, or write it when *confirm* is the code from its preview."""

    if not (reason := reason.strip()):
        raise SeasonStateError("Say why the tournament is cancelled; clubs and parents see the reason")
    snapshot = service.load(season)
    tournament = tournament_in(snapshot.schedule["plan"], tournament_id)
    report, outcome = confirmed_step(
        service,
        season=season,
        operation={"op": "cancel", "tournament_id": tournament_id, "reason": reason, "final": True},
        reason=reason,
        confirm=confirm,
        actor=actor,
        request_id=request_id or f"cancel-{tournament_id}",
    )
    return {
        **outcome,
        "tournament": tournament_facts(tournament),
        "teams": _teams(tournament, report["team_consequences"]),
        "was_held_back": tournament_id in held_back_ids(snapshot.schedule["plan"], snapshot.decisions),
        "approval_withdrawn": is_protected(snapshot.decisions["decisions"].get(tournament_id) or {}),
        "earlier_changes_set_aside": [
            {key: item.get(key) for key in ("id", "request_id", "kind", "field", "value", "note")}
            for item in active_change_protections(snapshot.decisions)
            if str(item.get("tournament_id") or "") == tournament_id
        ],
        "people_to_tell": report["cancellations"][0]["notifications_required"],
    }


def _teams(tournament: Mapping[str, Any], consequences: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each team that loses the tournament, with its number of tournaments before and after."""

    rows = []
    for team in tournament.get("teams") or []:
        club, label = str(team.get("club") or ""), str(team.get("label") or "")
        age_group = str(team.get("age_group") or tournament.get("age_group") or "")
        change = consequences.get(f"{club}|{label}|{age_group}") or {}
        counts = {when: (change.get(when) or {}).get("tournament_count") for when in ("before", "after")}
        rows.append({"club": club, "label": label, "guest": bool(team.get("guest")), **counts})
    return rows


__all__ = ["cancel_tournament"]
