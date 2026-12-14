"""Deterministic, read-only comparison of two season exports.

Facade: :func:`build_export_diff`. Tournament-data equality is decided only by
the publication-evidence owner's canonical delta
(``publication.evidence.build_republish_delta``) over the operational
projections each export manifest retains; artifacts are compared by content,
never by bytes, and never edit canonical state or any export.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from tournament_scheduler.publication.evidence import (
    PublicationEvidenceError,
    build_republish_delta,
)

from .compare import ADDED, REMOVED, compare_directories
from .render import render_json, render_table
from .resolve import ExportDiffError, resolve_export, side_descriptor

EXPORT_DIFF_SCHEMA_VERSION = 1
FAIL_ON_CHOICES = ("tournament-data", "booking-evidence", "unexpected-artifacts")

__all__ = [
    "EXPORT_DIFF_SCHEMA_VERSION",
    "FAIL_ON_CHOICES",
    "ExportDiffError",
    "build_export_diff",
    "fail_on_triggered",
    "render_json",
    "render_table",
]


def _tournament_data(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    old = before.get("schedule_projection")
    new = after.get("schedule_projection")
    if isinstance(old, Mapping) and isinstance(new, Mapping):
        try:
            delta = build_republish_delta(old, new)
        except PublicationEvidenceError as exc:
            return {"status": "not_determinable", "reason": str(exc)}
        changed = delta["summary"]
        dirty = changed["added"] or changed["removed"] or changed["changed"]
        return {"status": "changed" if dirty else "unchanged", "basis": "operational_projection", **delta}
    revision = before.get("canonical_revision")
    if revision and revision == after.get("canonical_revision"):
        return {"status": "unchanged", "basis": "identical_canonical_revision"}
    return {
        "status": "not_determinable",
        "reason": "an export has no retained operational projection and the canonical revisions differ",
    }


def build_export_diff(
    *,
    season: str,
    from_ref: str,
    to_ref: str,
    export_root: Path,
    pages_season_pointer: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Compare two exports of *season*; raises :class:`ExportDiffError` if not comparable."""

    from_dir, from_manifest = resolve_export(
        from_ref,
        season=season,
        export_root=export_root,
        pages_season_pointer=pages_season_pointer,
    )
    to_dir, to_manifest = resolve_export(
        to_ref,
        season=season,
        export_root=export_root,
        pages_season_pointer=pages_season_pointer,
    )
    tournament = _tournament_data(from_manifest, to_manifest)
    entries = compare_directories(from_dir, to_dir, tournament_data_clean=tournament["status"] == "unchanged")
    changed = [e for e in entries if e["status"] == "changed"]
    presence = [e for e in entries if e["status"] in (ADDED, REMOVED)]
    classes: dict[str, int] = {}
    for entry in changed:
        classes[entry["classification"]] = classes.get(entry["classification"], 0) + 1
    booking_changed = sorted(e["path"] for e in changed if e["classification"] == "booking_evidence")
    return {
        "schema_version": EXPORT_DIFF_SCHEMA_VERSION,
        "season": season,
        "from": side_descriptor(from_ref, from_manifest),
        "to": side_descriptor(to_ref, to_manifest),
        "tournament_data": tournament,
        "booking_evidence": [
            {"path": e["path"], **e.get("booking_evidence", {})} for e in entries if e["path"] in booking_changed
        ],
        "artifacts": entries,
        "summary": {
            "identical": sum(1 for e in entries if e["status"] == "identical"),
            "identical_except_metadata": sum(
                1 for e in entries if e["status"] == "identical" and e.get("metadata_differs")
            ),
            "changed_by_class": dict(sorted(classes.items())),
            "added": sum(1 for e in presence if e["status"] == ADDED),
            "removed": sum(1 for e in presence if e["status"] == REMOVED),
            "unexpected_presence_changes": sum(1 for e in presence if not e["expected"]),
        },
    }


def fail_on_triggered(report: Mapping[str, Any], fail_on: str | None) -> bool:
    """Whether the explicit ``--fail-on`` condition holds for *report*."""

    if fail_on == "tournament-data":
        return report["tournament_data"]["status"] != "unchanged"
    if fail_on == "booking-evidence":
        return any(
            e.get("status_transitions")
            or e.get("count_changes")
            or e.get("tournaments_added")
            or e.get("tournaments_removed")
            for e in report["booking_evidence"]
        )
    if fail_on == "unexpected-artifacts":
        return report["summary"]["unexpected_presence_changes"] > 0
    return False
