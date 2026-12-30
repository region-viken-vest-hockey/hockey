"""Repairs, previews and comparisons resolve through the one rule catalog."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.source_trees import parsed_source
from tournament_scheduler.participation.team_schedule_quality import compare_team_schedule_profiles
from tournament_scheduler.repair.local_options import REPAIR_PROVIDERS
from tournament_scheduler.rules import catalog

PACKAGE = Path(__file__).resolve().parents[1] / "tournament_scheduler"

# Compared codes that are not scheduling rules.
_OTHER_CODES = {
    "artifact_missing": "export artifact check",
    "artifacts_missing": "export artifact check",
    "opponent": "replacement-search ranking dimension",
    "travel": "replacement-search ranking dimension",
    "unknown": "placeholder for a blocker without a code",
}


def _providers() -> set[str]:
    return {
        provider
        for entry in catalog.RULE_CATALOG
        for provider in (*entry.mutation_providers, *entry.search_providers)
    }


def test_every_repair_family_serves_a_catalogued_rule() -> None:
    providers = _providers()
    missing = {
        family: enumerate_fn.__module__
        for family, enumerate_fn, _apply_fn in REPAIR_PROVIDERS
        if enumerate_fn.__module__ not in providers
    }
    assert missing == {}, f"name each repair module as a provider of the rule it serves: {missing}"


def test_code_providers_are_named_by_module_so_they_can_be_checked() -> None:
    # Operator commands ("season move", "guest-fill") are the only other providers.
    unnamed = sorted(p for p in _providers() if "_" in p and not p.startswith("tournament_scheduler."))
    assert unnamed == []


def test_validation_rejects_a_provider_that_does_not_exist(monkeypatch) -> None:
    broken = catalog.RuleEntry(
        id="broken_rule", classification=catalog.SOFT_OBJECTIVE, meaning="x",
        canonical_owner="tournament_scheduler.rules.catalog", input_source="x",
        mutation_providers=("tournament_scheduler.repair.no_such_repair",), tests=("tests/test_rule_catalog.py",),
    )
    monkeypatch.setattr(catalog, "RULE_CATALOG", (broken,))
    assert any("provider not importable" in problem for problem in catalog.validate_catalog())


def _profile(*, good: bool, slight: bool = False) -> dict:
    def pick(best: int, a_little_worse: int, worst: int) -> int:
        return best if good else a_little_worse if slight else worst

    clubs = 4 if good else 1
    return {
        "tournament_count": pick(6, 5, 3),
        "spacing": {"gaps_under_7": pick(0, 1, 2), "gaps_under_14": pick(0, 1, 3)},
        "temporal": {"max_gap_days": pick(20, 25, 160)},
        "opponents": {"unique_opponents": pick(12, 10, 3), "repeat_excess_over_2": pick(0, 1, 6)},
        "club_opponents": {
            "measure": "games" if good else "co_attendance",
            "distinct_clubs": clubs,
            "club_counts": [{"club": "Jar", "exposure_index": 1.0 if good else 9.0,
                             "exposure_share": 0.2 if good else 1.0, "encounters": 2 if good else 20}],
            "co_attendance": {
                "distinct_clubs": clubs,
                "club_counts": [{"club": "Jar", "exposure_index": 1.0 if good else 9.0,
                                 "exposure_share": 0.2 if good else 1.0, "encounters": 2 if good else 20}],
            },
        },
        "travel_km": pick(100, 110, 900),
    }


def test_every_code_a_schedule_comparison_reports_has_a_rule() -> None:
    before = _profile(good=True)
    reported: set[str] = set()
    for after in (_profile(good=False), _profile(good=False, slight=True)):
        comparison = compare_team_schedule_profiles(before, after)
        reported |= {item["code"] for item in (*comparison["material_regressions"], *comparison["warnings"])}

    # Both the material and the diagnostic form of each measure were reached.
    assert {"participation_count_changed", "temporal_coverage_worse", "temporal_coverage_materially_worse",
            "travel_worse", "travel_materially_worse", "fewer_unique_opponents", "opponent_measure_changed",
            "more_repeated_opponent_excess", "fewer_distinct_opponent_clubs"} <= reported
    assert {code for code in reported if catalog.rule_id_for_comparison_code(code) is None} == set()


def test_a_removed_teams_new_shortfall_belongs_to_the_participation_rule() -> None:
    assert catalog.rule_id_for_comparison_code("participation_shortfall_worsened") == "participation_target"
    assert catalog.rule_id_for_comparison_code("participation_hard_max_exceeded") == "participation_hard_max"


def test_diagnostic_comparison_codes_never_gain_an_adoption_tier() -> None:
    codes = {code for entry in catalog.RULE_CATALOG for code in entry.comparison_codes}
    assert codes
    assert {code for code in codes if catalog.priority_tier_for_regression(code) is not None} == set()


def _is_code(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "code" or node.id.endswith("_code")
    if isinstance(node, ast.BoolOp):
        return _is_code(node.values[0])
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "code"
    if isinstance(node, ast.Call) and node.args:
        if isinstance(node.func, ast.Name) and node.func.id == "str":
            return _is_code(node.args[0])
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            return isinstance(node.args[0], ast.Constant) and node.args[0].value == "code"
    return False


def test_code_that_branches_on_a_literal_code_uses_a_registered_one() -> None:
    unknown: dict[str, str] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        for node in ast.walk(parsed_source(path)):
            if not isinstance(node, ast.Compare) or not any(map(_is_code, (node.left, *node.comparators))):
                continue
            for operand in (node.left, *node.comparators):
                if _is_code(operand):
                    continue
                for item in ast.walk(operand):
                    value = getattr(item, "value", None) if isinstance(item, ast.Constant) else None
                    if (
                        isinstance(value, str) and value and value not in _OTHER_CODES
                        and catalog.rule_id_for_comparison_code(value) is None
                    ):
                        unknown[value] = f"{path.relative_to(PACKAGE)}:{node.lineno}"
    assert unknown == {}, f"register these codes in the rule catalog: {unknown}"
