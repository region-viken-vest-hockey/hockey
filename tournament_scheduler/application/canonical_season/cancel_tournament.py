"""Cancel one tournament for good, in one step with one confirmation.

The preview says what the cancellation does and returns a short code. The same call with that
code writes it. Nothing else has to be released first: an approval, a lock or an earlier agreed
change protects a tournament from being changed by mistake, not from the operator who cancels it
by name. The change itself is one :func:`batch_maintenance` operation, so every other gate applies.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.change_protections import active_change_protections

from .batch import batch_maintenance
from .cancellation import held_back_ids
from .plain_consequences import other_consequences

_CODE_LENGTH = 8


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
    tournament = next(
        (row for row in snapshot.schedule["plan"].get("tournaments") or [] if str(row.get("id")) == tournament_id), None
    )
    if tournament is None:
        raise SeasonStateError(f"Unknown tournament {tournament_id}")
    arguments: dict[str, Any] = {
        "season": season,
        "operations": [{"op": "cancel", "tournament_id": tournament_id, "reason": reason, "final": True}],
        "scope": [tournament_id],
        "request_id": request_id or f"cancel-{tournament_id}",
        "actor": actor,
        "note": reason,
        "include_booked_fairness": False,
    }
    report = batch_maintenance(service, dry_run=True, **arguments)
    if report["verdict"]["review"]["required"]:
        # The operator accepts exactly what the preview shows: the teams and what else gets worse.
        arguments["accept_reviewed_consequences"] = report["verdict"]["review"]["token"]
        arguments["accept_regression_reason"] = reason
        report = batch_maintenance(service, dry_run=True, **arguments)
    token = str(report["reviewed_token"])
    code = token.rpartition("-")[2][:_CODE_LENGTH]
    record = snapshot.decisions["decisions"].get(tournament_id) or {}
    result = {
        "season": season,
        "tournament": {
            "id": tournament_id,
            **{key: str(tournament.get(key) or "") for key in ("age_group", "date", "start_time", "arena", "host_club")},
        },
        "reason": reason,
        "can_apply": not report["refused"],
        "blocked_by": list(report["refusal_reasons"]),
        "teams": _teams(tournament, report["team_consequences"]),
        "also_worse": other_consequences(report),
        "was_held_back": tournament_id in held_back_ids(snapshot.schedule["plan"], snapshot.decisions),
        "approval_withdrawn": record.get("status") == "approved",
        "earlier_changes_set_aside": [
            {key: item.get(key) for key in ("id", "request_id", "kind", "field", "value", "note")}
            for item in active_change_protections(snapshot.decisions)
            if str(item.get("tournament_id") or "") == tournament_id
        ],
        "people_to_tell": report["cancellations"][0]["notifications_required"],
        "confirm": None if report["refused"] else code,
        "applied": False,
    }
    if confirm is None:
        return result
    if report["refused"]:
        raise SeasonStateError(f"Cannot cancel {tournament_id}: {'; '.join(report['refusal_reasons'])}")
    if confirm.strip() != code:
        raise SeasonStateError(
            "The confirmation code does not match. The season, the tournament or the reason changed after the preview; "
            "run it again without --confirm and read the new preview"
        )
    applied = batch_maintenance(
        service, expected_revision=report["before_canonical_revision"], expected_token=token, **arguments
    )
    return {**result, "applied": True, "canonical_state_revision": applied["canonical_state_revision"]}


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
