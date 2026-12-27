"""Shared executable read-only operate capability profile (issue966 bounded slice).

This module defines the canonical read-only capability profile for the ``operate`` API.
It is the single source of truth for which capabilities are available (deny-by-default,
read-only only) and their metadata (parameters, readiness requirements, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Any

from tournament_scheduler.application.canonical_season.move_search import MAX_SCOPE_TOURNAMENTS
from tournament_scheduler.application.canonical_season.request_preview import PREVIEWABLE_TYPES

from .change_set import CHANGE_FIELDS, MAX_CHANGES
from .tools import Capability

_TEXT = {"type": "string"}
_TEAM = {
    "type": "object", "properties": {"club": _TEXT, "label": _TEXT, "age_group": _TEXT}, "required": ["club", "label"],
}
_CHANGE = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": list(CHANGE_FIELDS)},
        **{name: _TEXT for required, optional in CHANGE_FIELDS.values() for name in (*required, *optional)},
    },
    "required": ["op"],
}


class ProfileKind(str, Enum):
    """Profile kinds: only read-only is defined for issue966 bounded slice."""

    READ_ONLY = "read_only"


@dataclass(frozen=True)
class CapabilityDescriptor:
    """Describes one capability in the profile: name, kind, parameters, and readiness requirement."""

    name: str
    kind: str  # "inspect" | "search" | "preview" | "plan"
    description: str
    parameters: Mapping[str, Any]
    requires_readiness: bool = True
    requires_provider: bool = False
    requires_writable: bool = False


@dataclass(frozen=True)
class CapabilityProfile:
    """The canonical read-only operate capability profile.

    Deny-by-default: only explicitly listed capabilities are available.
    All capabilities are read-only (no mutation, no approval, no publication).
    """

    kind: ProfileKind
    capabilities: tuple[CapabilityDescriptor, ...]
    version: int = 6

    def get(self, name: str) -> CapabilityDescriptor | None:
        for cap in self.capabilities:
            if cap.name == name:
                return cap
        return None

    def names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.capabilities)

    def requires_provider(self, name: str) -> bool:
        cap = self.get(name)
        return cap.requires_provider if cap else False

    def requires_writable(self, name: str) -> bool:
        cap = self.get(name)
        return cap.requires_writable if cap else False

    def requires_readiness(self, name: str) -> bool:
        cap = self.get(name)
        return cap.requires_readiness if cap else True  # default to true for safety


# The canonical read-only profile for issue966 bounded slice.
# Capabilities from ToolRegistry, all read-only.
READ_ONLY_PROFILE = CapabilityProfile(
    kind=ProfileKind.READ_ONLY,
    capabilities=(
        CapabilityDescriptor(
            name=Capability.SEASON_SUMMARY.value,
            kind="inspect",
            description="Get season summary including revision, lifecycle, and tournament list",
            parameters={"type": "object", "properties": {"season": {"type": "string"}}, "required": ["season"]},
            requires_readiness=True,
        ),
        CapabilityDescriptor(
            name=Capability.TOURNAMENT_INSPECTION.value,
            kind="inspect",
            description="Inspect a single tournament's placement, constraints, and verification detail",
            parameters={
                "type": "object",
                "properties": {"season": {"type": "string"}, "tournament_id": {"type": "string"}},
                "required": ["season", "tournament_id"],
            },
            requires_readiness=True,
        ),
        CapabilityDescriptor(
            name=Capability.ICE_TIME_SOURCES.value,
            kind="search",
            description="List configured ice-time sources and their evidence status",
            parameters={"type": "object", "properties": {}, "required": []},
            requires_readiness=True,
        ),
        CapabilityDescriptor(
            name=Capability.MOVE_PREVIEW.value,
            kind="preview",
            description="Preview a tournament move (date/arena/host/time) without applying",
            parameters={
                "type": "object",
                "properties": {
                    "season": {"type": "string"},
                    "tournament_id": {"type": "string"},
                    "dimension": {"type": "string", "enum": ["date", "start_time", "arena", "host_club"]},
                    "value": {"type": "string"},
                    "expected_revision": {"type": "string"},
                    "timezone": {"type": "string"},
                },
                "required": ["season", "tournament_id", "dimension", "value", "expected_revision", "timezone"],
            },
            requires_readiness=True,
            requires_provider=False,
            requires_writable=True,
        ),
        CapabilityDescriptor(
            name=Capability.CONSTRAINTS.value,
            kind="inspect",
            description="Show the accepted requests and rules that apply to a team, a tournament or a date",
            parameters={
                "type": "object",
                "properties": {"season": _TEXT, "team": _TEXT, "tournament_id": _TEXT, "date": _TEXT},
                "required": ["season"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.BOOKING_STATUS.value,
            kind="inspect",
            description="Show which tournaments have booked ice, for one host club or the whole season",
            parameters={
                "type": "object", "properties": {"season": _TEXT, "host_club": _TEXT}, "required": ["season"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.MOVE_CANDIDATES.value,
            kind="search",
            description="Find dates with verified free ice at the same host, each with its consequences, without moving",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT,
                    "tournament_ids": {
                        "type": "array", "items": _TEXT, "minItems": 1, "maxItems": MAX_SCOPE_TOURNAMENTS,
                    },
                },
                "required": ["season", "tournament_ids"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.REPLACEMENT_CANDIDATES.value,
            kind="search",
            description="Find the best teams to take one team's place in a tournament, without changing the roster",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT, "tournament_id": _TEXT, "replace_team_label": _TEXT,
                    "legal_only": {"type": "boolean"},
                },
                "required": ["season", "tournament_id", "replace_team_label"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.SHORTAGE_CANDIDATES.value,
            kind="search",
            description="Find roster changes that give teams the tournaments they are missing, checked together "
                        "against every rule and ready for change_preview, and say why each remaining shortage "
                        "is not solved, without changing the season",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT, "club": _TEXT, "age_group": _TEXT,
                    "skip_tournament_ids": {"type": "array", "items": _TEXT, "minItems": 1, "maxItems": 50},
                },
                "required": ["season"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.CHANGE_PREVIEW.value,
            kind="preview",
            description="Preview one or several changes together (move, swap, add, replace or remove a team, "
                        "cancel, restore), without changing the season",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT, "expected_revision": _TEXT,
                    "changes": {"type": "array", "items": _CHANGE, "minItems": 1, "maxItems": MAX_CHANGES},
                },
                "required": ["season", "expected_revision", "changes"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.REQUEST_PREVIEW.value,
            kind="preview",
            description="Show which tournaments a new request would affect (a team cannot play, days between "
                        "tournaments, two teams that must not meet, a rink that is closed), without recording it",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT, "type": {"type": "string", "enum": list(PREVIEWABLE_TYPES)},
                    "teams": {"type": "array", "items": _TEAM, "minItems": 1, "maxItems": 2},
                    "date_from": _TEXT, "date_to": _TEXT, "min_days": {"type": "integer"}, "arena": _TEXT,
                },
                "required": ["season", "type"],
            },
        ),
        CapabilityDescriptor(
            name=Capability.CHANGE_HISTORY.value,
            kind="inspect",
            description="Show what was changed, when, by whom and why, newest first: for a team, a tournament, "
                        "the whole season, or only requests that are still open",
            parameters={
                "type": "object",
                "properties": {
                    "season": _TEXT, "team": _TEXT, "tournament_id": _TEXT, "open_only": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["season"],
            },
        ),
    ),
)
