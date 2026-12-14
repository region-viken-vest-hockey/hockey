"""Resolve ``--from``/``--to`` references to export directories (read-only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from tournament_scheduler.publication.export_lifecycle import (
    find_export_manifests,
    read_export_manifest,
)

PUBLISHED = "published"
CURRENT = "current"


class ExportDiffError(RuntimeError):
    """A reference cannot be resolved or the two sides are not comparable."""


def resolve_export(
    ref: str,
    *,
    season: str,
    export_root: Path,
    pages_season_pointer: Callable[[], dict[str, Any] | None] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Return ``(export_dir, manifest)`` for an export id, ``published`` or ``current``.

    ``published`` requires a *pages_season_pointer* callback that returns the
    season-specific Pages pointer ``{"run_id": "...", "bundle_fingerprint": "..."}``
    read from one pinned local git commit.  The function matches by exact
    ``pages_run_id`` / ``pages_bundle_fingerprint`` identity recorded in the
    export manifest; it never falls back to the newest published export or a
    canonical-revision match.  Pass an explicit export id to bypass the pointer.
    """

    if ref == PUBLISHED:
        if pages_season_pointer is None:
            raise ExportDiffError(
                "cannot resolve 'published': no Pages season pointer available; "
                "pass --pages-ref <ref> or use an explicit export id"
            )
        pointer = pages_season_pointer()
        if pointer is None:
            raise ExportDiffError(
                "cannot resolve 'published': Pages season pointer returned nothing; "
                "pass --pages-ref <ref> or use an explicit export id"
            )
        pointer_run_id = str(pointer.get("run_id") or "").strip()
        pointer_bundle_fp = str(pointer.get("bundle_fingerprint") or "").strip()
        if not pointer_run_id or not pointer_bundle_fp:
            raise ExportDiffError(
                "Pages season pointer is missing run_id or bundle_fingerprint; pass an explicit export id"
            )
        records = [
            r
            for r in find_export_manifests(export_root)
            if r.get("lifecycle_status") == "published"
            and r.get("canonical_season") == season
            and str(r.get("pages_run_id") or "").strip() == pointer_run_id
            and str(r.get("pages_bundle_fingerprint") or "").strip() == pointer_bundle_fp
        ]
        if not records:
            raise ExportDiffError(
                f"no published export found for season {season} matching Pages pointer "
                f"run_id={pointer_run_id!r} bundle_fingerprint={pointer_bundle_fp!r}; "
                "pass an explicit export id"
            )
        if len(records) > 1:
            ids = [r.get("export_id") for r in records]
            raise ExportDiffError(
                f"ambiguous: {len(records)} published exports for season {season} match "
                f"Pages pointer run_id={pointer_run_id!r}; found ids {ids!r}; "
                "pass an explicit export id"
            )
        manifest = records[0]
    elif ref == CURRENT:
        records = [r for r in find_export_manifests(export_root) if r.get("canonical_season") == season]
        if not records:
            raise ExportDiffError(f"no export found for season {season} under {export_root}")
        manifest = records[0]
    else:
        directory = export_root / ref
        if Path(ref).name != ref or not directory.is_dir():
            raise ExportDiffError(f"export {ref!r} not found under {export_root}")
        found = read_export_manifest(directory)
        if found is None:
            raise ExportDiffError(f"export {ref!r} has no readable export manifest")
        manifest = dict(found, export_dir=str(directory))
    if manifest.get("canonical_season") != season:
        raise ExportDiffError(
            f"export {manifest.get('export_id')!r} belongs to season "
            f"{manifest.get('canonical_season')!r}, not {season!r}; refusing to compare seasons"
        )
    return Path(str(manifest["export_dir"])), dict(manifest)


def side_descriptor(ref: str, manifest: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ref": ref,
        "export_id": manifest.get("export_id"),
        "canonical_season": manifest.get("canonical_season"),
        "canonical_revision": manifest.get("canonical_revision"),
        "lifecycle_status": manifest.get("lifecycle_status"),
        "export_fingerprint": manifest.get("export_fingerprint"),
    }
