"""Local read-only state, source freshness and approval projections."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_directory import EXPORT_CONTEXT_FILE_NAME
from tournament_scheduler.infrastructure.canonical_season_layout import (
    detect_layout,
)

from .local_store_support import (
    _compute_fingerprint,
    _compute_revision,
    _season_root,
)
from .local_store_io import (
    _read_json,
)
from .local_store_locking import (
    _season_read_lock,
)
from .local_store_payloads import (
    _load_canonical_payloads,
)


def projection(self, season: str, *, include: frozenset[str] | None = None) -> Mapping[str, Any]:
    """Return a read-only projection of the canonical state."""
    with _season_read_lock(self.config, season):
        payloads = _load_canonical_payloads(self.config, season)
        if payloads is None:
            from tournament_scheduler.application.ports.common import PortError, PortErrorCode
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")

        schedule, decisions = payloads
        export_context = None
        export_path = _season_root(self.config, season) / EXPORT_CONTEXT_FILE_NAME
        if export_path.exists():
            export_context = _read_json(export_path)

        projection = {
            "season": season,
            "revision": _compute_revision(schedule, decisions),
            "fingerprint": _compute_fingerprint(schedule),
            "layout": detect_layout(_season_root(self.config, season)),
            "has_export_context": export_context is not None,
        }

        if include is None or "schedule" in include:
            projection["schedule"] = dict(schedule)
        if include is None or "decisions" in include:
            projection["decisions"] = dict(decisions)
        if include is None or "export_context" in include:
            projection["export_context"] = dict(export_context) if export_context else None

        return projection
