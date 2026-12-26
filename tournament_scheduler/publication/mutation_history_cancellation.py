"""Replay of batch cancellation/restoration/replacement/addition history onto a published projection."""

from __future__ import annotations

from typing import Any, Mapping


class _BatchHistoryError(RuntimeError):
    """Raised when a batch cancel/restore history entry is malformed."""


def apply_batch_cancel_restore(
    projection: dict[str, dict[str, Any]],
    details: Mapping[str, Any],
    applied: list[dict[str, Any]],
    *,
    error: type[Exception] = _BatchHistoryError,
) -> None:
    """Apply a batch's cancellations, then its restorations, in recorded order."""

    for key, cancelled, event in (
        ("cancellations", True, "batch_cancel"),
        ("restorations", False, "batch_restore"),
    ):
        for record in details.get(key) or []:
            if not isinstance(record, Mapping):
                raise error(f"batch {key[:-1]} history entry is not an object")
            tournament_id = str(record.get("tournament_id") or "")
            entry = projection.get(tournament_id)
            if entry is None:
                continue
            entry["cancelled"] = cancelled
            entry["cancellation_reason"] = str(record.get("reason") or "") if cancelled else ""
            applied.append({"event": event, "tournament_id": tournament_id})


def apply_batch_replacements(
    projection: dict[str, dict[str, Any]],
    details: Mapping[str, Any],
    applied: list[dict[str, Any]],
    replace: Any,
    participant_key: Any,
    error: type[Exception] = _BatchHistoryError,
) -> None:
    """Apply a batch's participant replacements and additions, one tournament at a time."""

    for record in details.get("replacements") or []:
        if not isinstance(record, Mapping):
            raise error("batch replacement history entry is not an object")
        tournament_id = str(record.get("tournament_id") or "")
        age_group = str(record.get("age_group") or "")
        removed_team, added_team = record.get("removed_team"), record.get("added_team")
        if not (tournament_id and age_group and isinstance(removed_team, Mapping) and isinstance(added_team, Mapping)):
            raise error("batch replacement history is missing tournament id, age group or teams")
        replace(projection.get(tournament_id), participant_key(removed_team, age_group), participant_key(added_team, age_group))
        applied.append({"event": "batch_replacement", "tournament_id": tournament_id})
    for record in details.get("additions") or []:
        if not isinstance(record, Mapping):
            raise error("batch addition history entry is not an object")
        tournament_id, added_team = str(record.get("tournament_id") or ""), record.get("added_team")
        if not tournament_id or not isinstance(added_team, Mapping):
            raise error("batch addition history is missing tournament id or team")
        replace(projection.get(tournament_id), "", participant_key(added_team, str(record.get("age_group") or "")))
        applied.append({"event": "batch_addition", "tournament_id": tournament_id})
