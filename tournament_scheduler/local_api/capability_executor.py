"""Readiness-first capability executor with deny-by-default enforcement (issue966 bounded slice).

This module executes capabilities from a profile with:
- Deny-by-default: capability must exist in profile
- Readiness-first: verified readiness required before execution
- Actionable unsupported/missing authority reporting
- Delegation to ToolRegistry for actual invocation
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Protocol

from .capability_arguments import argument_problems
from .contracts import ApiError, OperatorIntent
from .tools import Capability, ToolRegistry, ToolRefused
from .readiness import ReadinessCheck, ReadinessReport, ReadinessStatus
from .capability_profile import CapabilityProfile


class UnsupportedReason(str, Enum):
    """Actionable reasons why a capability is unsupported."""

    NOT_IN_PROFILE = "not_in_profile"
    READINESS_NOT_VERIFIED = "readiness_not_verified"
    PROVIDER_NOT_CONFIGURED = "provider_not_configured"
    SEASON_SEALED = "season_sealed"
    OPERATOR_NOT_AUTHORIZED = "operator_not_authorized"
    INVALID_ARGUMENTS = "invalid_arguments"
    REFUSED = "refused"
    INTERNAL = "internal"


#: What the operator or the host can do about each reason.
NEXT_STEPS = {
    UnsupportedReason.NOT_IN_PROFILE: "Use one of the listed capabilities. Changes are made by a person in the season tools.",
    UnsupportedReason.READINESS_NOT_VERIFIED: "Fix what the readiness report names, then ask again.",
    UnsupportedReason.PROVIDER_NOT_CONFIGURED: "Send a structured request, or connect an assistant first.",
    UnsupportedReason.SEASON_SEALED: "The season is published and sealed. Look for options with move_candidates or "
                                     "replacement_candidates and check them with change_preview; a person makes the change in the season tools.",
    UnsupportedReason.OPERATOR_NOT_AUTHORIZED: "Ask an operator with access to this season.",
    UnsupportedReason.INVALID_ARGUMENTS: "Correct the named arguments and ask again.",
    UnsupportedReason.REFUSED: "Read the detail: the season itself refused the request. Reload the season summary "
                               "if the detail says that it has changed.",
    UnsupportedReason.INTERNAL: "Report this as a fault; asking again will probably not help.",
}


@dataclass(frozen=True)
class CapabilityInvocationResult:
    """Result of a capability invocation through the profile."""

    capability: str
    success: bool
    result: Any | None = None
    error: UnsupportedReason | None = None
    detail: str | None = None
    readiness: ReadinessReport | None = None


class CapabilityProfileExecutor(Protocol):
    """Executor that enforces readiness-first and deny-by-default for a capability profile."""

    def execute(
        self,
        capability: str,
        arguments: Mapping[str, Any],
    ) -> CapabilityInvocationResult: ...


class ReadinessFirstExecutor:
    """Executes capabilities from a profile with readiness-first, deny-by-default enforcement.

    - Checks capability exists in profile (deny-by-default)
    - Verifies readiness before execution (readiness-first)
    - Reports actionable unsupported reasons
    - Delegates to ToolRegistry for actual invocation
    """

    def __init__(
        self,
        profile: CapabilityProfile,
        tool_registry: ToolRegistry,
        readiness_check: ReadinessCheck,
        season: str,
        operator: str,
        provider_configured: bool,
    ) -> None:
        self._profile = profile
        self._tools = tool_registry
        self._readiness = readiness_check
        self._season = season
        self._operator = operator
        self._provider_configured = provider_configured

    def execute(
        self,
        capability: str,
        arguments: Mapping[str, Any],
    ) -> CapabilityInvocationResult:
        # 1. Deny-by-default: capability must be in profile
        descriptor = self._profile.get(capability)
        if descriptor is None:
            return CapabilityInvocationResult(
                capability=capability,
                success=False,
                error=UnsupportedReason.NOT_IN_PROFILE,
                detail=f"Capability {capability!r} is not in the read-only profile",
            )

        problems = argument_problems(descriptor.parameters, arguments)
        if problems:
            return CapabilityInvocationResult(
                capability=capability,
                success=False,
                error=UnsupportedReason.INVALID_ARGUMENTS,
                detail="; ".join(problems),
            )

        # 2. Readiness-first: check readiness if required
        readiness: ReadinessReport | None = None
        if descriptor.requires_readiness:
            # Always the configured authoritative checker; callers cannot supply a report.
            readiness = self._readiness.check()
            if readiness.status is not ReadinessStatus.READY:
                return CapabilityInvocationResult(
                    capability=capability,
                    success=False,
                    error=UnsupportedReason.READINESS_NOT_VERIFIED,
                    detail=f"Readiness not verified: {readiness.reason_code.value} - {readiness.detail}",
                    readiness=readiness,
                )

        # 3. Provider check
        if descriptor.requires_provider:
            # Authoritative configured value only; callers cannot relax it.
            if not self._provider_configured:
                return CapabilityInvocationResult(
                    capability=capability,
                    success=False,
                    error=UnsupportedReason.PROVIDER_NOT_CONFIGURED,
                    detail="Capability requires a configured provider (router) which is not available",
                )

        # 4. Writable season check
        if descriptor.requires_writable:
            # Authoritative sealed check only; callers cannot relax it.
            if not self._season_writable(self._season_for(arguments)):
                return CapabilityInvocationResult(
                    capability=capability,
                    success=False,
                    error=UnsupportedReason.SEASON_SEALED,
                    detail="Capability requires a writable season; current season is sealed/read-only",
                )

        # 5. Execute via ToolRegistry
        try:
            if capability == Capability.MOVE_PREVIEW.value:
                result = self._tools.invoke(capability, intent=self._move_intent(arguments))
            else:
                result = self._tools.invoke(capability, **arguments)
            return CapabilityInvocationResult(
                capability=capability,
                success=True,
                result=result,
                readiness=readiness,
            )
        except ApiError as exc:  # a typed answer from the application, not a fault
            return CapabilityInvocationResult(
                capability=capability,
                success=False,
                error=UnsupportedReason.REFUSED,
                detail=f"{exc.code.value}: {exc.message}",
                readiness=readiness,
            )
        except ToolRefused as exc:
            return CapabilityInvocationResult(
                capability=capability,
                success=False,
                error=UnsupportedReason.INTERNAL,
                detail=f"Tool registry refused invocation: {exc}",
                readiness=readiness,
            )
        except Exception as exc:
            return CapabilityInvocationResult(
                capability=capability,
                success=False,
                error=UnsupportedReason.INTERNAL,
                detail=f"Capability execution failed: {type(exc).__name__}: {exc}",
                readiness=readiness,
            )

    def _season_for(self, arguments: Mapping[str, Any]) -> str:
        season = arguments.get("season", self._season)
        return season if isinstance(season, str) else self._season

    @staticmethod
    def _move_intent(arguments: Mapping[str, Any]) -> OperatorIntent:
        """Build the structured intent preview_move requires (it takes an intent, not kwargs)."""
        raw = {"request_id": "capability-preview", "gesture": "calendar_edit", **arguments}
        return OperatorIntent.parse(raw)

    def _season_writable(self, season: str) -> bool:
        """Authoritative ``sealed`` flag from SeasonUseCases.summary(); fail closed on anything else."""
        try:
            summary = self._tools.invoke(Capability.SEASON_SUMMARY.value, season=season)
        except Exception:
            return False
        if not isinstance(summary, Mapping):
            return False
        sealed = summary.get("sealed")
        if not isinstance(sealed, bool):
            return False
        return not sealed

    def discover(self) -> dict[str, Any]:
        """Return the full capability discovery document."""
        return {
            "profile_kind": self._profile.kind.value,
            "profile_version": self._profile.version,
            "capabilities": [
                {
                    "name": c.name,
                    "kind": c.kind,
                    "description": c.description,
                    "parameters": c.parameters,
                    "requires_readiness": c.requires_readiness,
                    "requires_provider": c.requires_provider,
                    "requires_writable": c.requires_writable,
                }
                for c in self._profile.capabilities
            ],
        }


def create_readiness_first_executor(
    tool_registry: ToolRegistry,
    readiness_check: ReadinessCheck,
    season: str,
    operator: str,
    provider_configured: bool,
) -> ReadinessFirstExecutor:
    """Factory for the standard read-only profile executor."""
    from .capability_profile import READ_ONLY_PROFILE
    return ReadinessFirstExecutor(
        profile=READ_ONLY_PROFILE,
        tool_registry=tool_registry,
        readiness_check=readiness_check,
        season=season,
        operator=operator,
        provider_configured=provider_configured,
    )


def unsupported_to_error(reason: UnsupportedReason, detail: str) -> dict[str, Any]:
    """Convert unsupported reason to actionable error payload."""
    return {
        "error": "unsupported_capability",
        "reason": reason.value,
        "detail": detail,
        "actionable": reason != UnsupportedReason.INTERNAL,
        "next_step": NEXT_STEPS[reason],
    }
