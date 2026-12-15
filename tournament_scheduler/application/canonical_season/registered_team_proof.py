"""Allowlist-based full-state preservation proof for a registered-team addition.

Compares the complete canonical state (schedule, decisions, export context)
before and after. Only the new pool entry, its provenance, the dependent
problem fingerprints and the history entry may differ; any other difference,
in any top-level field, is reported and must block the write.
"""

from __future__ import annotations

from typing import Any, Iterator, Mapping

Path = tuple[Any, ...]

_POOL_FIELDS: frozenset[Path] = frozenset(
    {
        ("schedule", "verification_context", "problem_fingerprint"),
        ("schedule", "promoted_from", "verification_context_problem_fingerprint"),
        ("decisions", "updated_at"),
        # Set by the store at commit time, so only allowed when comparing against a reload.
        ("decisions", "canonical_state_revision"),
    }
)
_ADDITIONS: Path = ("schedule", "verification_context", "registered_team_additions")
_APPENDED: tuple[Path, ...] = (
    ("schedule", "verification_context", "problem", "teams"),
    ("decisions", "history"),
    ("schedule", "verification_context", "registered_team_additions"),
)


def _diff(before: Any, after: Any, path: Path = ()) -> Iterator[Path]:
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        for key in sorted(set(before) | set(after), key=str):
            if key not in before or key not in after:
                yield (*path, key)
            else:
                yield from _diff(before[key], after[key], (*path, key))
    elif isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            if index >= len(before) or index >= len(after):
                yield (*path, index)
            else:
                yield from _diff(before[index], after[index], (*path, index))
    elif before != after or type(before) is not type(after):
        yield path


def _allowed(path: Path, before: Mapping[str, Any], *, allow_revision: bool) -> bool:
    if path == ("decisions", "canonical_state_revision"):
        return allow_revision
    if path in _POOL_FIELDS:
        return True
    if path == _ADDITIONS:
        # The provenance list may be created by the first addition; once it exists it is append-only,
        # so removing it (or replacing it with a non-list) is never allowed.
        context = before.get("schedule", {}).get("verification_context", {})
        return isinstance(context, Mapping) and _ADDITIONS[-1] not in context
    for prefix in _APPENDED:
        if path[: len(prefix)] == prefix and len(path) == len(prefix) + 1:
            node: Any = before
            for key in prefix:
                node = node.get(key) if isinstance(node, Mapping) else None
            return isinstance(path[-1], int) and path[-1] >= len(node or [])
    return False


def unexpected_changes(
    before: Mapping[str, Any], after: Mapping[str, Any], *, allow_revision: bool = False
) -> list[str]:
    """Return dotted paths that differ outside the allowlist (empty means preserved)."""

    return [
        ".".join(str(part) for part in path)
        for path in _diff(before, after)
        if not _allowed(path, before, allow_revision=allow_revision)
    ]


def state_of(snapshot: Any) -> dict[str, Any]:
    """The complete canonical state the store owns, as plain data."""

    return {
        "schedule": snapshot.schedule,
        "decisions": snapshot.decisions,
        "export_context": snapshot.export_context,
    }
