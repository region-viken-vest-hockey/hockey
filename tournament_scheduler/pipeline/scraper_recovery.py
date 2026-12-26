"""Recovery hints and blocked-source warnings for Stage 2 scraping."""

from __future__ import annotations

import os
from typing import Any

from .source_capability import resolve_source_capability
from .state import PipelineState, StageName


def _recovery_hint_for_source(source_name: str) -> str:
    """Return a Norwegian hint that explains how to recover from a blocked source."""
    try:
        capability = resolve_source_capability(source_name)
        strategy = capability.strategy
        if strategy and capability.requires_credentials:
            engine = strategy.engine.value.replace("_", " ")
            vars_list = ", ".join(strategy.credential_env_vars)
            missing = [var for var in strategy.credential_env_vars if not os.environ.get(var)]
            if missing:
                credential_text = f"Mangler miljovariablene {', '.join(missing)}."
            else:
                credential_text = f"Fyll innloggingsdetaljene for {engine}."
            return (
                f"{credential_text} Kildens innlogging bruker {vars_list}. Kjor `rvv-miniputt run` pa nytt nar kilden er tilgjengelig, "
                "eller bruk `rvv-miniputt run --allow-missing-sources` for a fortsette med delvise resultater."
            )
    except Exception:
        pass
    return (
        "Kjor `rvv-miniputt run` pa nytt nar kalenderen er tilgjengelig, "
        "eller bruk `rvv-miniputt run --allow-missing-sources` for a fortsette med delvise resultater."
    )


def _blocked_sources_warning(
    blocked: list[dict[str, Any]],
    state: PipelineState,
    *,
    allow_missing_sources: bool,
) -> str:
    names = ", ".join(sorted({b.get('name', '?') for b in blocked})) or "ukjent kilde"
    path = state.checkpoint_path(StageName.SCRAPING)
    first = blocked[0] if blocked else {}
    recovery = first.get("recovery_hint") or _recovery_hint_for_source(first.get("name", ""))
    prefix = "Delvise resultater er lagret" if allow_missing_sources else "Delvise resultater er lagret, men Stage 2 er markert som feilet"
    return f"{prefix} i {path}. Blokkerte kilder: {names}. {recovery}"


def _empty_sources_warning(empty_sources: list[dict[str, Any]], state: PipelineState) -> str:
    names = ", ".join(sorted({s.get('name', '?') for s in empty_sources})) or "ukjent kilde"
    path = state.checkpoint_path(StageName.SCRAPING)
    return (
        f"Stage 2 er ferdig, men tomme kilder ble funnet i {path}: {names}. "
        "Dette betyr at kalenderen returnerte 0 hendelser i perioden, ikke at skraperen krasjet."
    )
