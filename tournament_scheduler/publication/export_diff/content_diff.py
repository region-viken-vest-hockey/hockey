"""List what differs between two normalized artifacts."""

from __future__ import annotations

import difflib
from typing import Any, Mapping

from .artifacts import SAMPLE_LIMIT, Artifact


def _diff_cells(old: Mapping[str, str], new: Mapping[str, str], limit: int | None) -> dict[str, Any]:
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    return {
        "changed": len(changed),
        "added": len(added),
        "removed": len(removed),
        "samples": [
            {"at": key, "before": old.get(key), "after": new.get(key)}
            for key in sorted(changed + added + removed)[:limit]
        ],
    }


def _diff_lines(old: tuple[str, ...], new: tuple[str, ...], limit: int | None = SAMPLE_LIMIT) -> dict[str, Any]:
    # Use SequenceMatcher so that moving text between sections is detected
    # (Counter/multiset comparison misses pure order changes).
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    gone: list[str] = []
    came: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            gone.extend(old[i1:i2])
        if tag in ("insert", "replace"):
            came.extend(new[j1:j2])
    return {
        "removed": len(gone),
        "added": len(came),
        "removed_samples": gone[:limit],
        "added_samples": came[:limit],
    }


def _has_cell_changes(summary: Mapping[str, Any]) -> bool:
    return bool(summary["changed"] or summary["added"] or summary["removed"])


def diff_artifacts(old: Artifact, new: Artifact, limit: int | None = SAMPLE_LIMIT) -> tuple[bool, dict[str, Any]]:
    """Return whether the content differs, and the counts with at most *limit* examples of each kind."""

    if old.kind != new.kind:
        return True, {"kind_change": [old.kind, new.kind]}
    if old.kind == "binary":
        return old.digest != new.digest, {}
    if old.kind in ("xlsx", "json"):
        summary = _diff_cells(old.cells, new.cells, limit)
        return _has_cell_changes(summary), summary
    summary = _diff_lines(old.lines, new.lines, limit)
    differs = bool(summary["added"] or summary["removed"])
    if old.kind == "html":
        data = _diff_cells(old.cells, new.cells, limit)
        if _has_cell_changes(data):
            return True, {**summary, "data": data}
    return differs, summary


__all__ = ["diff_artifacts"]
