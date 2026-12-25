"""Handlers for the read-only canonical-season checks, keyed by subcommand."""

from __future__ import annotations

from .season_calendar_completeness_command import _cmd_season_audit_calendar_completeness
from .season_placement_audit_command import _cmd_season_audit_placements
from .season_verify_change_command import _cmd_season_verify_change

READ_ONLY_CHECKS = {
    "audit-calendar-completeness": _cmd_season_audit_calendar_completeness,
    "audit-placements": _cmd_season_audit_placements,
    "verify-change": _cmd_season_verify_change,
}

__all__ = ["READ_ONLY_CHECKS"]
