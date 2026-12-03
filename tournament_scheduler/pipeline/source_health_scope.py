"""Configured-source inventory for read-only pipeline health reporting."""

from __future__ import annotations

from typing import Any

from .cache_manager import cache_source_identity_matches
from .capability_result import CapabilityResult
from .state import PipelineState, StageName


def configured_sources(state: PipelineState, observed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep every configured source, including rows outside a scoped scrape.

    Latest observations keep their ordering for compatibility. Missing configured
    rows are marked as not evaluated, never as empty calendars or failed scrapes.
    """
    config = state.read_stage(StageName.CONFIG) or {}
    def identity(source):
        return tuple(str(source.get(key) or "") for key in ("name", "type", "url"))
    identities = {identity(source) for source in observed}
    return [*observed, *[
        {**source, "not_evaluated": True}
        for source in config.get("sources") or []
        if identity(source) not in identities
    ]]


def source_scrape_timestamp(source: dict[str, Any], cache_entry: dict[str, Any], previous_entry: dict[str, Any]) -> str | None:
    """Never attribute another same-name feed's scrape time to this source."""
    entries = (cache_entry, previous_entry) if source.get("not_evaluated") else (cache_entry,)
    for entry in entries:
        if cache_source_identity_matches(entry, source):
            return entry.get("scrape_timestamp")
    # Stage 2's own timestamp is already bound to its source result, unlike a
    # configured (not evaluated) row or a name-keyed legacy cache record.
    return None if source.get("not_evaluated") else source.get("scrape_timestamp")


def not_evaluated_result(source: dict[str, Any], freshness: dict[str, Any]) -> CapabilityResult:
    name = str(source.get("name") or "unknown")
    return CapabilityResult(
        status="warning", capability=f"source_health:{name}",
        summary=f"{name}: not evaluated in latest snapshot (not an empty calendar)",
        evidence=[f"last_scraped_at={freshness['last_scraped_at']}",
                  f"age_hours={freshness['age_hours']}",
                  f"freshness_reason={freshness['freshness_reason']}"],
        problems=["Configured source is outside the latest scrape snapshot; current coverage is unknown."],
        suggested_actions=["Review this source before drawing calendar absence conclusions."],
        confidence=0.0, requires_human=False, artifacts=[],
    )
