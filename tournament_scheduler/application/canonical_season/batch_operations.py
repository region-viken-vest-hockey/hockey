"""Normalization of atomic-batch operation payloads (``canonical-scenario/1``)."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

from .batch_new_tournament import ADD_TOURNAMENT, normalize_new_tournament

_BATCH_MOVE_FIELDS: tuple[str, ...] = ("date", "arena", "host_club", "start_time")


def _removal_reason(raw: Mapping[str, Any]) -> dict[str, str]:
    """Who approved that a team leaves a published tournament, when it was given."""

    reason = raw.get("removal_reason")
    if reason is None:
        return {}
    if not isinstance(reason, str) or not reason.strip():
        raise SeasonStateError("removal_reason must be text that says who approved the removal")
    return {"removal_reason": reason.strip()}


def _flag(raw: Mapping[str, Any], name: str) -> bool:
    """A choice that changes what a removal means, so ``"false"`` or ``1`` is refused, not guessed."""

    value = raw.get(name)
    if value is not None and not isinstance(value, bool):
        raise SeasonStateError(f"{name} must be true or false")
    return value is True


def _normalize_batch_operation(raw: Any) -> dict[str, Any]:
    """Validate and normalize one atomic-batch operation payload."""

    if not isinstance(raw, Mapping):
        raise SeasonStateError("Each batch operation must be a JSON object")
    op = str(raw.get("op") or raw.get("operation") or raw.get("action") or "").strip().lower()
    if op in ("move", "placement_move"):
        tournament_id = str(raw.get("tournament_id") or raw.get("id") or "").strip()
        if not tournament_id:
            raise SeasonStateError("A batch move operation requires tournament_id")
        operation = {
            "op": "move",
            "tournament_id": tournament_id,
            "date": raw.get("date"),
            "arena": raw.get("arena"),
            "host_club": raw.get("host_club"),
            "start_time": raw.get("start_time"),
            "allow_cross_half": bool(raw.get("allow_cross_half", False)),
        }
        if not any(operation[field] is not None for field in _BATCH_MOVE_FIELDS):
            raise SeasonStateError(
                f"A batch move for {tournament_id} requires at least one placement field"
            )
        return operation
    if op in ("swap", "swap_participants", "participant_swap"):
        resolved = {
            "tournament_a": str(raw.get("tournament_a") or raw.get("tournament_a_id") or "").strip(),
            "team_a": str(raw.get("team_a") or raw.get("team_a_label") or "").strip(),
            "tournament_b": str(raw.get("tournament_b") or raw.get("tournament_b_id") or "").strip(),
            "team_b": str(raw.get("team_b") or raw.get("team_b_label") or "").strip(),
        }
        missing = sorted(key for key, value in resolved.items() if not value)
        if missing:
            raise SeasonStateError(
                "A batch swap_participants operation requires " + ", ".join(missing)
            )
        return {"op": "swap_participants", **resolved, **_removal_reason(raw)}
    if op in ("cancel", "cancel_tournament"):
        tournament_id = str(raw.get("tournament_id") or raw.get("id") or "").strip()
        if not tournament_id:
            raise SeasonStateError("A batch cancel operation requires tournament_id")
        return {
            "op": "cancel",
            "tournament_id": tournament_id,
            "reason": str(raw.get("reason") or raw.get("note") or ""),
            **({"final": True} if raw.get("final") is True else {}),
        }
    if op in ("restore", "restore_tournament", "uncancel"):
        tournament_id = str(raw.get("tournament_id") or raw.get("id") or "").strip()
        if not tournament_id:
            raise SeasonStateError("A batch restore operation requires tournament_id")
        return {
            "op": "restore",
            "tournament_id": tournament_id,
            "reason": str(raw.get("reason") or raw.get("note") or ""),
        }
    if op in ("remove_participant", "remove-participant", "participant_removal", "withdraw"):
        tournament_id = str(raw.get("tournament_id") or raw.get("id") or "").strip()
        remove_team = str(
            raw.get("remove_team") or raw.get("team") or raw.get("remove_team_label") or ""
        ).strip()
        if not tournament_id or not remove_team:
            raise SeasonStateError(
                "A batch remove_participant operation requires tournament_id and remove_team"
            )
        absent, withdrawal = _flag(raw, "absent"), _flag(raw, "reconcile_withdrawal")
        if absent and withdrawal:
            raise SeasonStateError("A team is absent from one tournament or has left the age group, not both")
        return {
            "op": "remove_participant",
            "tournament_id": tournament_id,
            "remove_team": remove_team,
            "reconcile_withdrawal": withdrawal,
            **({"absent": True} if absent else {}),
            **_removal_reason(raw),
        }
    if op in ("replace_participant", "replace-participant", "participant_replacement", "replace"):
        tournament_id = str(raw.get("tournament_id") or raw.get("id") or "").strip()
        remove_team = str(raw.get("remove_team") or raw.get("remove_team_label") or "").strip()
        add_team = str(raw.get("add_team") or raw.get("add_team_label") or "").strip()
        if not (tournament_id and remove_team and add_team):
            raise SeasonStateError(
                "A batch replace_participant operation requires tournament_id, remove_team and add_team"
            )
        return {
            "op": "replace_participant",
            "tournament_id": tournament_id,
            "remove_team": remove_team,
            "add_team": add_team,
            **_removal_reason(raw),
        }
    if op == "add_participant":
        tournament_id = str(raw.get("tournament_id") or "").strip()
        add_team = str(raw.get("add_team") or "").strip()
        if not (tournament_id and add_team):
            raise SeasonStateError("A batch add_participant operation requires tournament_id and add_team")
        return {"op": "add_participant", "tournament_id": tournament_id, "add_team": add_team}
    if op == ADD_TOURNAMENT:
        return normalize_new_tournament(raw)
    raise SeasonStateError(f"Unsupported batch operation {op!r}")


def _batch_operation_tournament_ids(operation: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the tournament ids one normalized batch operation references."""

    op = operation.get("op")
    if op == "move":
        return (str(operation.get("tournament_id") or ""),)
    if op == "swap_participants":
        return (
            str(operation.get("tournament_a") or ""),
            str(operation.get("tournament_b") or ""),
        )
    if op in ("cancel", "restore"):
        return (str(operation.get("tournament_id") or ""),)
    if op in ("remove_participant", "replace_participant", "add_participant", ADD_TOURNAMENT):
        return (str(operation.get("tournament_id") or ""),)
    return ()
