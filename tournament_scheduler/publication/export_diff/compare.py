"""Compare two export directories artifact by artifact and classify each change."""

from __future__ import annotations

import difflib
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from tournament_scheduler.pipeline.pages_bundle import DEFAULT_ALLOWED_FILENAMES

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


def _presence_expected(name: str, status: str) -> bool:
    """Whether an artifact appearing/disappearing is expected.

    Draft-vs-published lifecycle files may be present on either side. A page
    in the public bundle definition may legitimately be *added* relative to an
    older export (pages are introduced over time); one disappearing is not.
    """

    if name in EXPECTED_PRESENCE_VARIES:
        return True
    return status == ADDED and name in DEFAULT_ALLOWED_FILENAMES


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


def _collect_leaf_strings(obj: Any, out: set[str]) -> None:
    """Recursively collect all non-empty string leaf values from a JSON-like structure."""
    if isinstance(obj, str):
        if obj:
            out.add(obj)
    elif isinstance(obj, Mapping):
        for v in obj.values():
            _collect_leaf_strings(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_leaf_strings(item, out)


def _diff_matches_schedule(diff_summary: dict, schedule_values: frozenset[str]) -> bool:
    """Return True if any changed value in *diff_summary* appears in *schedule_values*.

    Uses substring matching (min-length 3) so that short ids like team codes
    still participate; purely cosmetic strings that share no substring with the
    schedule data fall through to False.  Conservative: returns True when
    *schedule_values* is empty (no projection data available).
    """
    if not schedule_values:
        return True
    min_len = 3
    long_schedule = frozenset(sv for sv in schedule_values if len(sv) >= min_len)
    if not long_schedule:
        return True

    def _matches(val: str) -> bool:
        return any(sv in val or val in sv for sv in long_schedule if len(val) >= min_len)

    for sample in diff_summary.get("samples", []):
        for key in ("before", "after"):
            val = sample.get(key)
            if val is not None and _matches(str(val)):
                return True
    for key in ("added_samples", "removed_samples"):
        for line in diff_summary.get(key, []):
            if _matches(line):
                return True
    return False


def _classify(
    rel: str,
    *,
    tournament_data_clean: bool,
    diff_summary: dict | None = None,
    schedule_values: frozenset[str] = frozenset(),
) -> str:
    name = PurePosixPath(rel).name
    if name == BOOKING_ARTIFACT:
        return BOOKING_EVIDENCE
    if name in _METADATA_NAMES:
        return METADATA
    if name.lower().endswith(_SCHEDULE_SUFFIXES):
        if tournament_data_clean:
            return PRESENTATION
        # Per-artifact check: only tournament_data when the diff contains values
        # that actually appear in the schedule projection; unrelated presentation
        # changes (e.g. a cover xlsx with branding text) stay "presentation".
        if diff_summary is not None and not _diff_matches_schedule(diff_summary, schedule_values):
            return PRESENTATION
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
    from_dir: Path,
    to_dir: Path,
    *,
    tournament_data_clean: bool,
    schedule_values: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Return one deterministic entry per artifact path in either export."""

    before = set(list_artifacts(from_dir))
    after = set(list_artifacts(to_dir))
    entries: list[dict[str, Any]] = []
    for rel in sorted(before | after):
        name = PurePosixPath(rel).name
        if rel not in after or rel not in before:
            status = REMOVED if rel in before else ADDED
            entries.append(
                {
                    "path": rel,
                    "status": status,
                    "classification": "added_removed",
                    "expected": _presence_expected(name, status),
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
            "classification": _classify(
                rel,
                tournament_data_clean=tournament_data_clean,
                diff_summary=summary if differs else None,
                schedule_values=schedule_values,
            ),
        }
        notes = [n for n in (old.normalization_note, new.normalization_note) if n]
        if notes:
            entry["normalization_note"] = "; ".join(notes)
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
