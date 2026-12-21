"""Recognise export-only bookkeeping in a dirty season checkout (#1041).

``season export`` records "a fresh export covers this revision" in tracked
files (``schedule.json``, ``season.json``, ``decisions/operations.json``,
``decisions/history.json``) and regenerates ``change-log.md``. None of that
changes canonical placements or the canonical revision, but it leaves the tree
dirty, which used to turn ``operate-preflight`` into ``REVIEW_REQUIRED``.

This module decides, from file contents alone, whether *every* dirty tracked
path is exactly that bookkeeping. It fails closed: any other path, any staged
change, any field outside the closed allow-lists below, or anything it cannot
parse means "not export bookkeeping", and the caller keeps ``local_changes``.

Stdlib only and free of package imports so the bare-``python3`` preflight
script can load this file directly, like ``readiness.py``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

# Fields ``mark_export_fresh`` rewrites; nothing else may differ.
EXPORT_STATE_FIELDS = frozenset(
    {"status", "requires_fresh_export", "fresh_at", "fresh_by", "fresh_canonical_revision", "export_dir"}
)
PROMOTED_FROM_FIELDS = frozenset(
    {"export_fresh_at", "export_fresh_revision", "export_stale", "export_stale_reason", "export_stale_at"}
)
EXPORT_HISTORY_EVENT = "mark_export_fresh"

_SEASON_FILE = re.compile(
    r"^season/(?P<season>[^/]+)/(?P<file>schedule\.json|season\.json|change-log\.md"
    r"|decisions/operations\.json|decisions/history\.json)$"
)
_GENERATED_MARKER = "Generated from canonical"

#: ``read(path)`` returns the file text or ``None`` when it does not exist.
Reader = Callable[[str], "str | None"]


@dataclass(frozen=True)
class ExportBookkeeping:
    """Verdict for one dirty-path set. ``verified`` implies ``offending`` is empty."""

    verified: bool
    paths: tuple[str, ...]
    offending: tuple[str, ...] = ()


def _without(mapping: Any, keys: frozenset[str]) -> Any:
    if not isinstance(mapping, dict):
        return mapping
    return {key: value for key, value in mapping.items() if key not in keys}


def _only_allowed_keys_differ(old: Any, new: Any, allowed: frozenset[str]) -> bool:
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    return _without(old, allowed) == _without(new, allowed)


def _schedule_ok(old: Any, new: Any) -> bool:
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    old_promoted, new_promoted = old.get("promoted_from"), new.get("promoted_from")
    if not _only_allowed_keys_differ(old_promoted or {}, new_promoted or {}, PROMOTED_FROM_FIELDS):
        return False
    return _without(old, frozenset({"promoted_from"})) == _without(new, frozenset({"promoted_from"}))


def _season_ok(old: Any, new: Any) -> bool:
    """Only partition digests may move; revision, layout and names stay identical."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    if _without(old, frozenset({"partitions"})) != _without(new, frozenset({"partitions"})):
        return False
    old_parts, new_parts = old.get("partitions"), new.get("partitions")
    if not isinstance(old_parts, list) or not isinstance(new_parts, list) or len(old_parts) != len(new_parts):
        return False
    return all(
        _only_allowed_keys_differ(a, b, frozenset({"sha256"})) for a, b in zip(old_parts, new_parts)
    )


def _operations_ok(old: Any, new: Any) -> bool:
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    if _without(old, frozenset({"export_state", "updated_at"})) != _without(
        new, frozenset({"export_state", "updated_at"})
    ):
        return False
    return _only_allowed_keys_differ(
        old.get("export_state") or {}, new.get("export_state") or {}, EXPORT_STATE_FIELDS
    )


def _history_ok(old: Any, new: Any) -> bool:
    """The only change is appended ``mark_export_fresh`` events."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    # A season that has never recorded history stores ``{}``; the first export
    # creates the key.
    old_events, new_events = old.get("history", []), new.get("history")
    if _without(old, frozenset({"history"})) != _without(new, frozenset({"history"})):
        return False
    if not isinstance(old_events, list) or not isinstance(new_events, list):
        return False
    if new_events[: len(old_events)] != old_events:
        return False
    return all(
        isinstance(event, dict) and event.get("event") == EXPORT_HISTORY_EVENT
        for event in new_events[len(old_events) :]
    )


_JSON_CHECKS: dict[str, Callable[[Any, Any], bool]] = {
    "schedule.json": _schedule_ok,
    "season.json": _season_ok,
    "decisions/operations.json": _operations_ok,
    "decisions/history.json": _history_ok,
}


def _path_ok(path: str, head: Reader, worktree: Reader) -> bool:
    match = _SEASON_FILE.match(path)
    if match is None:
        return False
    name = match.group("file")
    new_text = worktree(path)
    if new_text is None:
        return False
    if name == "change-log.md":
        # A regenerated projection; it must still declare itself generated.
        return head(path) is not None and _GENERATED_MARKER in new_text
    old_text = head(path)
    if old_text is None:
        return False
    try:
        return _JSON_CHECKS[name](json.loads(old_text), json.loads(new_text))
    except ValueError:
        return False


def classify_export_bookkeeping(
    entries: list[tuple[str, str]], head: Reader, worktree: Reader
) -> ExportBookkeeping:
    """Classify dirty tracked entries given as ``(XY status, path)`` pairs.

    ``X`` (index) must be blank for every entry: staged work is never
    bookkeeping. An empty entry list is not bookkeeping (nothing is dirty).
    """
    if not entries:
        return ExportBookkeeping(False, ())
    paths = tuple(sorted(path for _, path in entries))
    offending = tuple(
        path
        for status, path in sorted(entries, key=lambda item: item[1])
        if status[:1] != " " or not _path_ok(path, head, worktree)
    )
    return ExportBookkeeping(not offending, paths, offending)
