"""Locality guard for the participation domain package (issue #650)."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "tournament_scheduler"
PARTICIPATION_DIR = PACKAGE_ROOT / "participation"

PARTICIPATION_MODULES = {
    "club_age_group_fairness",
    "deviation_outcome",
    "deviation_repair",
    "fairness_model",
    "fairness_scoring",
    "home_representation",
    "late_entry",
    "opponent_diversity",
    "participant_pool_consequences",
    "participant_pools",
    "finished_periods",
    "shortages",
    "target_evidence",
    "targets",
    "team_schedule_quality",
    "temporal_coverage",
    "tournament_shape",
    "withdrawals",
    "withdrawn_targets",
}

FLAT_PARTICIPATION_MODULES = {
    "fairness_model",
    "fairness_scoring",
    "home_representation",
    "opponent_diversity",
    "participation_deviation_repair",
    "participation_targets",
    "participation_withdrawals",
    "team_schedule_quality",
    "temporal_coverage",
}


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def test_participation_domain_modules_live_in_participation_package():
    assert {path.stem for path in PARTICIPATION_DIR.glob("*.py") if path.stem != "__init__"} == PARTICIPATION_MODULES


def test_flat_participation_modules_do_not_reappear_at_package_root():
    flat = sorted(path.name for path in PACKAGE_ROOT.glob("*.py") if path.stem in FLAT_PARTICIPATION_MODULES)
    assert flat == []


def test_participation_package_does_not_depend_on_cli_or_infrastructure():
    offenders = {}
    for path in PARTICIPATION_DIR.glob("*.py"):
        forbidden = sorted(
            module
            for module in _imported_modules(path)
            if module.startswith(("tournament_scheduler.cli", "tournament_scheduler.infrastructure"))
        )
        if forbidden:
            offenders[path.name] = forbidden
    assert offenders == {}
