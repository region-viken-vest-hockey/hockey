"""Default immutable Pages run id for an export bundle (issue #1040)."""

from __future__ import annotations

import re
from pathlib import Path

from .export_lifecycle import read_export_manifest

_EXPORT_ID = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2})(\d{2})")


def derive_run_id(export_dir: str | Path) -> str | None:
    """``export_id`` ``2026-12-20T2214`` -> ``run-2026-12-20T22-14``.

    Returns ``None`` when the bundle has no usable ``export_id``.
    """
    manifest = read_export_manifest(export_dir) or {}
    match = _EXPORT_ID.fullmatch(str(manifest.get("export_id") or ""))
    return f"run-{match.group(1)}-{match.group(2)}" if match else None
