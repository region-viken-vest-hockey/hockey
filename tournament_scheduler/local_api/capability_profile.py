"""Shared executable read-only operate capability profile (issue966 bounded slice).

This module defines the canonical read-only capability profile for the ``operate`` API.
It is the single source of truth for which capabilities are available (deny-by-default,
read-only only) and their metadata (parameters, readiness requirements, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Any

from .tools import Capability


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
    version: int = 1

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
# Four capabilities from ToolRegistry, all read-only.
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
    ),
)