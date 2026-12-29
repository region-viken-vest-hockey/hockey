"""The shape of one change and of several changes made as one decision.

Pure data checks without I/O. What the changes mean for a season is decided by the canonical dry-run.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

MOVE_DIMENSIONS = ("date", "start_time", "arena", "host_club")
MAX_CHANGES = 10
MAX_TEXT = 200

#: Required and optional fields of each change. Every value is text.
CHANGE_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "move": (("tournament_id",), MOVE_DIMENSIONS),
    "swap_participants": (("tournament_a", "team_a", "tournament_b", "team_b"), ("removal_reason",)),
    "replace_participant": (("tournament_id", "remove_team", "add_team"), ("removal_reason",)),
    "add_participant": (("tournament_id", "add_team"), ()),
    "remove_participant": (("tournament_id", "remove_team"), ("removal_reason",)),
    "cancel": (("tournament_id",), ("reason",)),
    "restore": (("tournament_id",), ("reason",)),
}
_TOURNAMENT_FIELDS = ("tournament_id", "tournament_a", "tournament_b")


def placement_problem(dimension: str, value: str) -> str | None:
    if dimension == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "date must be YYYY-MM-DD"
    if dimension == "start_time" and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        return "start_time must be HH:MM"
    return None


def _checked(change: Any) -> dict[str, str]:
    if not isinstance(change, Mapping):
        raise ValueError("it must be an object")
    given = {str(key): value for key, value in change.items() if value is not None}  # absent, as a typed client sends it
    fields = CHANGE_FIELDS.get(str(given.get("op")))
    if fields is None:
        raise ValueError(f"op must be one of: {', '.join(CHANGE_FIELDS)}")
    required, optional = fields
    unknown = sorted(set(given) - {"op", *required, *optional})
    if unknown:
        raise ValueError(f"{', '.join(unknown)} does not belong to {given['op']}")
    if any(not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT for value in given.values()):
        raise ValueError(f"every value must be non-empty text of at most {MAX_TEXT} characters")
    missing = [name for name in required if name not in given]
    if missing:
        raise ValueError(f"{given['op']} needs {', '.join(missing)}")
    for name in MOVE_DIMENSIONS:
        problem = placement_problem(name, given[name]) if name in given else None
        if problem:
            raise ValueError(problem)
    return given


def parse_change_set(changes: Any) -> tuple[dict[str, str], ...]:
    """The changes with only the fields that were given; ``ValueError`` names the first problem."""
    if not isinstance(changes, (list, tuple)) or not 1 <= len(changes) <= MAX_CHANGES:
        raise ValueError(f"give a list of 1 to {MAX_CHANGES} changes")
    checked = []
    for position, change in enumerate(changes, start=1):
        try:
            checked.append(_checked(change))
        except ValueError as exc:
            raise ValueError(f"change {position}: {exc}") from exc
    return tuple(checked)


def affected_tournaments(changes: Sequence[Mapping[str, str]]) -> frozenset[str]:
    return frozenset(change[field] for change in changes for field in _TOURNAMENT_FIELDS if field in change)
