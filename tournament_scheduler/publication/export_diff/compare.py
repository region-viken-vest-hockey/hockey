"""Compare two export directories artifact by artifact and classify each change."""

from __future__ import annotations

from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .artifacts import SAMPLE_LIMIT, Artifact, normalize_artifact
from .booking import booking_has_changes, summarize_booking_evidence

TOURNAMENT_DATA = "tournament_data"
BOOKING_EVIDENCE = "booking_evidence"
PRESENTATION = "presentation"
METADATA = "metadata_lifecycle"
ADDED = "added"
REMOVED = "removed"

# Artifacts that legitimately exist only for some runs (draft vs published).
EXPECTED_PRESENCE_VARIES = frozenset(
    {
        "audit_context.json",
        "semantic_audit.json",
        "public_history.html",
        "export_parity.json",
        "evidence_bundle.json",
    }
)
_METADATA_NAMES = frozenset(
    {
        "export_manifest.json",
        "export_parity.json",
        "audit_context.json",
        "semantic_audit.json",
        "evidence_bundle.json",
        "manifest.json",
        "response_template.json",
    }
)
_SCHEDULE_SUFFIXES = (".xlsx", ".csv", ".ics")
BOOKING_ARTIFACT = "booking_reconciliation.json"


def list_artifacts(root: Path) -> list[str]:
    """Sorted POSIX relative paths of every file in an export."""

    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _classify(rel: str, *, tournament_data_clean: bool) -> str:
    name = PurePosixPath(rel).name
    if name == BOOKING_ARTIFACT:
        return BOOKING_EVIDENCE
    if name in _METADATA_NAMES:
        return METADATA
    if name.lower().endswith(_SCHEDULE_SUFFIXES) and not tournament_data_clean:
        return TOURNAMENT_DATA
    return PRESENTATION


def _sample(items: list[str]) -> list[str]:
    return items[:SAMPLE_LIMIT]


def _diff_cells(old: Mapping[str, str], new: Mapping[str, str]) -> dict[str, Any]:
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    return {
        "changed": len(changed),
        "added": len(added),
        "removed": len(removed),
        "samples": [
            {"at": key, "before": old.get(key), "after": new.get(key)}
            for key in _sample(sorted(changed + added + removed))
        ],
    }


def _diff_lines(old: tuple[str, ...], new: tuple[str, ...]) -> dict[str, Any]:
    gone = sorted((Counter(old) - Counter(new)).elements())
    came = sorted((Counter(new) - Counter(old)).elements())
    return {
        "removed": len(gone),
        "added": len(came),
        "removed_samples": _sample(gone),
        "added_samples": _sample(came),
    }


def _changed(old: Artifact, new: Artifact) -> tuple[bool, dict[str, Any]]:
    if old.kind != new.kind:
        return True, {"kind_change": [old.kind, new.kind]}
    if old.kind == "binary":
        return old.digest != new.digest, {}
    if old.kind in ("xlsx", "json"):
        summary = _diff_cells(old.cells, new.cells)
        return bool(summary["changed"] or summary["added"] or summary["removed"]), summary
    summary = _diff_lines(old.lines, new.lines)
    return bool(summary["added"] or summary["removed"]), summary


def compare_directories(
    from_dir: Path, to_dir: Path, *, tournament_data_clean: bool
) -> list[dict[str, Any]]:
    """Return one deterministic entry per artifact path in either export."""

    before = set(list_artifacts(from_dir))
    after = set(list_artifacts(to_dir))
    entries: list[dict[str, Any]] = []
    for rel in sorted(before | after):
        name = PurePosixPath(rel).name
        if rel not in after or rel not in before:
            entries.append(
                {
                    "path": rel,
                    "status": REMOVED if rel in before else ADDED,
                    "classification": "added_removed",
                    "expected": name in EXPECTED_PRESENCE_VARIES,
                }
            )
            continue
        old = normalize_artifact(from_dir / rel)
        new = normalize_artifact(to_dir / rel)
        differs, summary = _changed(old, new)
        entry: dict[str, Any] = {
            "path": rel,
            "kind": new.kind,
            "status": "changed" if differs else "identical",
            "classification": _classify(rel, tournament_data_clean=tournament_data_clean),
        }
        if not differs:
            entry["metadata_differs"] = old.metadata_digest != new.metadata_digest
            entry["classification"] = None
        else:
            if name == BOOKING_ARTIFACT:
                booking = summarize_booking_evidence(old.json_value, new.json_value)
                entry["booking_evidence"] = booking
                if not booking_has_changes(booking):
                    entry["note"] = "only event-table or fingerprint churn; no count or status change"
            entry["summary"] = summary
        entries.append(entry)
    return entries
