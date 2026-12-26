"""Handlers for the canonical-season checks and the season copy, keyed by subcommand."""

from __future__ import annotations

from .season_calendar_agreement_command import _cmd_season_calendar_agreement
from .season_calendar_completeness_command import (
    _cmd_season_audit_calendar_completeness,
    _cmd_season_review_calendar_event,
)
from .season_copy_command import _cmd_season_copy_to_store
from .season_placement_audit_command import _cmd_season_audit_placements
from .season_verify_change_command import _cmd_season_verify_change

READ_ONLY_CHECKS = {
    "calendar-agreement": _cmd_season_calendar_agreement,
    "audit-calendar-completeness": _cmd_season_audit_calendar_completeness,
    "review-calendar-event": _cmd_season_review_calendar_event,
    "copy-to-store": _cmd_season_copy_to_store,
    "audit-placements": _cmd_season_audit_placements,
    "verify-change": _cmd_season_verify_change,
}

__all__ = ["READ_ONLY_CHECKS"]
