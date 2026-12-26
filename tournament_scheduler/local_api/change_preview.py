"""Preview one or several changes together, without writing, for ``operate``.

A request such as "move this tournament and let another team take over the free place" is one
decision, so its changes are checked together on one copy of the season. The canonical batch
dry-run decides everything. This module only checks the shape of the request, binds it to the
revision that the operator looked at, and leaves out what an answer does not need.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.application.canonical_season.consequence_preview import preview_canonical_operation
from tournament_scheduler.application.canonical_season.consequence_contract import STATUS_STALE_REVISION
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService

from .contracts import MOVE_DIMENSIONS, ApiError, ErrorCode, check_placement_value
from .usecases import season_error

MAX_CHANGES = 10

#: Required and optional fields of each change. Every value is text.
CHANGE_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "move": (("tournament_id",), MOVE_DIMENSIONS),
    "swap_participants": (("tournament_a", "team_a", "tournament_b", "team_b"), ()),
    "replace_participant": (("tournament_id", "remove_team", "add_team"), ()),
    "remove_participant": (("tournament_id", "remove_team"), ()),
    "cancel": (("tournament_id",), ("reason",)),
    "restore": (("tournament_id",), ("reason",)),
}
_TOURNAMENT_FIELDS = ("tournament_id", "tournament_a", "tournament_b")
#: What the batch dry-run changed, by kind.
_CHANGE_KINDS = ("moves", "swaps", "replacements", "removals", "cancellations", "restorations")
#: Where the dry-run names each problem that blocks a change.
_REASON_LISTS = (
    "lock_violations", "change_protection_violations", "request_constraint_regressions",
    "hosting_responsibility_transfers",
)


class ChangePreview:
    def __init__(self, service: CanonicalSeasonService) -> None:
        self._service = service

    def preview(self, season: str, expected_revision: str, changes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        operations = _checked(changes)
        scope = sorted({change[field] for change in operations for field in _TOURNAMENT_FIELDS if field in change})
        try:
            result = preview_canonical_operation(
                self._service, operation="batch", season=season, expected_revision=expected_revision,
                operations=operations, scope=scope, request_id="operate-preview", actor="operate-preview")
        except Exception as exc:
            raise season_error(exc) from exc
        if result["verdict"]["status"] == STATUS_STALE_REVISION:
            raise ApiError(409, ErrorCode.STALE_REVISION, "expected revision is not the current revision",
                           current_revision=result["expected_revision"])
        details = result["details"]
        return {
            "season": season, "revision": result["expected_revision"],
            "changed_tournament_ids": result["changed_tournament_ids"],
            "changes": {kind: details[kind] for kind in _CHANGE_KINDS if details.get(kind)},
            "verdict": {key: result["verdict"][key] for key in ("status", "applicable", "checks", "blockers")},
            "reasons": _reasons(result),
            "consequences": result["consequences"],
        }


def _bad(position: int, message: str) -> ApiError:
    return ApiError(400, ErrorCode.BAD_REQUEST, f"change {position}: {message}")


def _checked(changes: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    if not 1 <= len(changes) <= MAX_CHANGES:
        raise ApiError(400, ErrorCode.BAD_REQUEST, f"give 1 to {MAX_CHANGES} changes")
    checked = []
    for position, change in enumerate(changes, start=1):
        fields = CHANGE_FIELDS.get(str(change.get("op")))
        if fields is None:
            raise _bad(position, f"op must be one of: {', '.join(CHANGE_FIELDS)}")
        required, optional = fields
        given = {name: value for name, value in change.items() if value is not None}
        unknown = sorted(set(given) - {"op", *required, *optional})
        if unknown:
            raise _bad(position, f"{', '.join(unknown)} does not belong to {given['op']}")
        if any(not isinstance(value, str) or not value.strip() for value in given.values()):
            raise _bad(position, "every value must be non-empty text")
        missing = [name for name in required if name not in given]
        if missing:
            raise _bad(position, f"{given['op']} needs {', '.join(missing)}")
        for dimension in MOVE_DIMENSIONS:
            if dimension in given:
                check_placement_value(dimension, given[dimension])
        checked.append(given)
    return checked


def _reasons(result: Mapping[str, Any]) -> list[str]:
    """Each problem in the words of the rule that found it, once."""
    details = result["details"]
    rows = list(result["findings"]["blocking"] or [])
    for name in _REASON_LISTS:
        rows.extend(details.get(name) or [])
    return list(dict.fromkeys(str(row["message"]) for row in rows if row.get("message")))
