"""Thin adapter mappings for the capability profile (issue966 bounded slice).

Projects the canonical read-only capability profile into adapter-native schema
shapes (Claude Code, Pi). These are schema projections, not enforcement: they do not
authenticate, authorize, or gate any call, and imply no HTTP or host enforcement.
"""

from __future__ import annotations

from typing import Any, Protocol

from .capability_profile import CapabilityProfile


class AdapterMapping(Protocol):
    """Protocol for adapter mappings: translate profile to adapter-native schema."""

    def to_tool_schema(self, profile: CapabilityProfile) -> list[dict[str, Any]]: ...


class ClaudeCodeMapping:
    """Thin mapping to Claude Code's tool schema (MCP-style function definitions)."""

    def to_tool_schema(self, profile: CapabilityProfile) -> list[dict[str, Any]]:
        """Convert profile capabilities to Claude Code function definitions."""
        tools = []
        for cap in profile.capabilities:
            # Schema projection only: this lists the profile's capabilities in Claude Code's
            # shape. It does not enforce anything; enforcement is in ReadinessFirstExecutor.
            tools.append({
                "name": f"rvv_operate_{cap.name}",
                "description": cap.description,
                "inputSchema": dict(cap.parameters),
            })
        return tools


class PiMapping:
    """Thin mapping to Pi's prompt template / tool schema."""

    def to_tool_schema(self, profile: CapabilityProfile) -> list[dict[str, Any]]:
        """Convert profile capabilities to Pi function definitions."""
        tools = []
        for cap in profile.capabilities:
            # Schema projection only, same profile as Claude Code; no enforcement here.
            tools.append({
                "name": f"rvv.operate.{cap.name}",
                "description": cap.description,
                "parameters": dict(cap.parameters),
            })
        return tools


# Singleton adapter mappings for reuse
CLAUDE_CODE_MAPPING = ClaudeCodeMapping()
PI_MAPPING = PiMapping()


def get_adapter_mapping(adapter: str) -> AdapterMapping | None:
    """Get adapter mapping by name. Returns None if adapter not supported."""
    if adapter == "claude_code":
        return CLAUDE_CODE_MAPPING
    if adapter == "pi":
        return PI_MAPPING
    return None