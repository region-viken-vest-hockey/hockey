"""Force-refreshed calendar scrape for promoted seasons, without canonical writes.

This is the one Stage 2 path behind both the committing calendar refresh and the
read-only calendar completeness audit. It reads canonical facts, scrapes into a
work directory (a temporary one by default) and returns the rebuilt evidence.
Persisting it is the caller's separate decision.
"""

from __future__ import annotations

import copy
import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from .scoped_refresh import prepare_refresh_config

# Promoted planning facts that stay authoritative while the workbook supplies
# only the source configuration.
_PROMOTED_CONFIG_KEYS = (
    "teams",
    "age_groups",
    "parallel_games",
    "rounds_per_tournament",
    "round_length_minutes",
    "ice_time_minutes",
    "participation_targets_by_age_group",
)


def scrape_calendar_evidence(
    *,
    problem: Mapping[str, Any],
    promoted_policy: Mapping[str, Any] | None,
    start: date,
    end: date,
    input_path: str | os.PathLike[str],
    work_dir: str | os.PathLike[str] | None = None,
    target_club: str | None = None,
    allow_missing_sources: bool = False,
    allow_source_policy_change: bool = False,
) -> dict[str, Any]:
    """Scrape every configured source and rebuild the planning problem in memory.

    Returns ``refused`` with the source-policy difference, before any network
    access, when the workbook sources differ from the promoted policy.
    """

    def _scrape_in(workspace: Path) -> dict[str, Any]:
        return _scrape_in_workspace(
            workspace,
            problem=problem,
            promoted_policy=promoted_policy,
            start=start,
            end=end,
            input_path=input_path,
            target_club=target_club,
            allow_missing_sources=allow_missing_sources,
            allow_source_policy_change=allow_source_policy_change,
        )

    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="rvv-calendar-refresh-") as tmp:
            return _scrape_in(Path(tmp))
    workspace = Path(work_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    return _scrape_in(workspace)


def _scrape_in_workspace(
    workspace: Path,
    *,
    problem: Mapping[str, Any],
    promoted_policy: Mapping[str, Any] | None,
    start: date,
    end: date,
    input_path: str | os.PathLike[str],
    target_club: str | None,
    allow_missing_sources: bool,
    allow_source_policy_change: bool,
) -> dict[str, Any]:
    from tournament_scheduler.pipeline import stage1_config, stage2_scraping
    from tournament_scheduler.pipeline.state import PipelineState
    from tournament_scheduler.planning.contract import build_planning_problem

    state = PipelineState(workspace)
    stage1_config.run(input_path, state, strict=True)
    config = stage1_config.load_effective_config(state, input_path=input_path)
    config["start_date"] = start.isoformat()
    config["end_date"] = end.isoformat()
    # Keep the promoted planning contract's non-source facts authoritative
    # for problem reconstruction; the current workbook supplies sources.
    for key in _PROMOTED_CONFIG_KEYS:
        if key in problem:
            config[key] = copy.deepcopy(problem[key])
    current_policy, source_policy_changes = prepare_refresh_config(config, promoted_policy, target_club)
    if source_policy_changes and not allow_source_policy_change:
        return {
            "refused": True,
            "source_policy": current_policy,
            "source_policy_changes": source_policy_changes,
        }
    scrape = stage2_scraping.run(
        config,
        state,
        datetime.combine(start, datetime.min.time()),
        datetime.combine(end, datetime.min.time()),
        strict=not allow_missing_sources,
        allow_missing_sources=allow_missing_sources,
        force_refresh=True,
    )
    baseline = problem.get("canonical_baseline")
    rebuilt = build_planning_problem(
        config,
        scrape,
        start,
        end,
        waivers=problem.get("operator_waivers") or [],
        canonical_baseline=baseline if isinstance(baseline, dict) else None,
    )
    return {
        "scrape": scrape,
        "rebuilt_problem": rebuilt,
        "source_policy": current_policy,
        "source_policy_changes": source_policy_changes,
    }


__all__ = ["scrape_calendar_evidence"]
