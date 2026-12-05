"""Thin adapter mappings for the capability profile (issue966 bounded slice).

Maps the canonical read-only capability profile to adapter-native schemas
(Claude Code, Pi) where real supported mechanisms exist.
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
            # Only include capabilities that have real mechanism support in Claude Code
            # (all read-only capabilities are supported via HTTP API)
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
            # Pi supports the same read-only capabilities via HTTP API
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