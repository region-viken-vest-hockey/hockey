"""Lifecycle metadata/retention finalization for timestamped and flat exports."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from tournament_scheduler.publication.export_lifecycle import write_draft_manifest


def export_destination(export_path: Path, *, timestamp_dir: str | None) -> Path:
    """Resolve and refuse immutable published directories before any render write."""
    from tournament_scheduler.publication.export_lifecycle import PUBLISHED_STATUS, read_export_manifest

    primary = export_path / timestamp_dir if timestamp_dir else export_path
    manifest = read_export_manifest(primary)
    if manifest and manifest.get("lifecycle_status") == PUBLISHED_STATUS:
        raise ValueError(f"refusing to render into published export directory: {primary}")
    return primary


def finalize_manifest(
    primary: Path,
    *,
    timestamped: bool,
    generated_at: str,
    export_fingerprint: str,
    source_run_id: str | None,
    canonical_season: str | None,
    canonical_revision: str | None,
    supersedes: Any,
    schedule_projection: dict,
    prune: Callable[[], list[str]],
) -> tuple[dict, list[str]]:
    """All successful canonical renders carry their exact revision/projection.

    Flat read-only renders need metadata too, but must never prune sibling
    exports. Retention remains exclusive to the existing timestamped lifecycle.
    """
    if not timestamped:
        from tournament_scheduler.publication.export_lifecycle import PUBLISHED_STATUS, read_export_manifest

        existing = read_export_manifest(primary)
        if existing and existing.get("lifecycle_status") == PUBLISHED_STATUS:
            # A flat re-render into a published export directory must not rewrite the
            # published record (its content hash is publication evidence).
            return existing, []
    manifest = write_draft_manifest(
        primary,
        export_id=primary.name,
        generated_at=generated_at,
        export_fingerprint=export_fingerprint,
        source_run_id=source_run_id,
        canonical_season=canonical_season,
        canonical_revision=canonical_revision,
        supersedes=supersedes,
        schedule_projection=schedule_projection,
    )
    return manifest, prune() if timestamped else []
