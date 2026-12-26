"""Stage 1 produces one canonical configuration; older names stop at the input boundary."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from tournament_scheduler.application.ports.common import SourceKind, SourceRef
from tournament_scheduler.input_adapters.normalize import normalize_raw_config
from tournament_scheduler.planning.config_contract import (
    ALIASES_USED_KEY,
    DEFAULT_MAX_HOSTING_DEVIATION,
    LEGACY_ALIASES,
    PLANNING_CONFIG_SCHEMA_VERSION,
    PlanningConfig,
    canonicalize_config,
)
from tournament_scheduler.planning.contract import build_planning_problem

PACKAGE = Path(__file__).resolve().parents[1] / "tournament_scheduler"

CANONICAL: dict[str, Any] = {
    "start_date": "2026-09-01",
    "end_date": "2027-04-30",
    "age_groups": ["U10"],
    "parallel_games": {"U10": 3},
    "round_length_minutes": {"U10": 15},
    "rounds_per_tournament": {"U10": 5},
    "ice_time_minutes": {"U10": 140},
    "max_hosting_deviation": 2,
    "max_hosting_days_per_month": 3,
    "teams": [{"club": "Jar", "label": "Jar 1", "age_group": "U10"}],
}
LEGACY: dict[str, Any] = {
    "startDate": "2026-09-01",
    "endDate": "2027-04-30",
    "ageGroups": ["U10"],
    "parallelGames": {"U10": {"parallelGames": 3}},
    "roundLengthMinutes": {"U10": 15},
    "roundsPerTournament": {"U10": 5},
    "iceTimeMinutes": {"U10": 140},
    "maxHostingDeviation": 2,
    "maxHostingDaysPerMonth": 3,
    "teams": [{"club": "Jar", "label": "Jar 1", "age_group": "U10"}],
}


def _effective(raw: dict[str, Any]) -> dict[str, Any]:
    parsed = canonicalize_config(raw)
    computed = {key: parsed[key] for key in ("teams", "round_length_minutes", "ice_time_minutes") if key in parsed}
    return PlanningConfig.from_inputs(parsed, computed).to_dict()


def _without_provenance(config: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in config.items() if key != "planning_config"}


def test_older_names_give_the_same_configuration_with_their_origin(caplog) -> None:
    canonical, legacy = _effective(CANONICAL), _effective(LEGACY)

    assert _without_provenance(legacy) == _without_provenance(canonical)
    assert canonical["planning_config"]["provenance"]["parallel_games"] == "configured"
    assert legacy["planning_config"]["provenance"]["parallel_games"] == "alias:parallelGames"
    for alias in LEGACY_ALIASES:
        assert f"'{alias}' er foreldet" in caplog.text


def test_canonical_input_passes_through_unchanged_and_silently(caplog) -> None:
    assert canonicalize_config(CANONICAL) == CANONICAL
    assert caplog.text == ""


def test_canonical_name_wins_over_its_older_name(caplog) -> None:
    result = canonicalize_config({"max_hosting_deviation": 2, "maxHostingDeviation": 9})
    assert result == {"max_hosting_deviation": 2}
    assert "ignoreres" in caplog.text


def test_missing_settings_get_the_one_default_and_say_so() -> None:
    raw = {key: value for key, value in CANONICAL.items() if not key.startswith("max_")}
    config = _effective(raw)

    assert config["max_hosting_deviation"] == DEFAULT_MAX_HOSTING_DEVIATION
    assert "max_hosting_days_per_month" not in config
    assert config["planning_config"]["schema_version"] == PLANNING_CONFIG_SCHEMA_VERSION
    assert config["planning_config"]["provenance"]["max_hosting_deviation"] == "default"
    assert config["planning_config"]["provenance"]["max_hosting_days_per_month"] == "not_set"


def test_serialization_does_not_depend_on_input_order() -> None:
    reversed_input = dict(reversed(list(CANONICAL.items())))
    assert json.dumps(_effective(CANONICAL)) == json.dumps(_effective(reversed_input))


def test_configured_fairness_thresholds_reach_later_stages() -> None:
    config = PlanningConfig.from_inputs(CANONICAL, {"fairness_thresholds": {"max_game_count_spread": 3}}).to_dict()
    assert config["fairness_thresholds"] == {"max_game_count_spread": 3}


@pytest.mark.parametrize(("extra", "expected"), [({"max_hosting_deviation": 3}, 3), ({"maxHostingDeviation": 5}, 1)])
def test_planning_reads_only_the_canonical_name(extra: dict[str, int], expected: int) -> None:
    config = {**CANONICAL, "teams": [], **extra}
    if "maxHostingDeviation" in extra:
        del config["max_hosting_deviation"]
    problem = build_planning_problem(config, None, date(2026, 9, 1), date(2027, 4, 30))
    assert problem["max_hosting_deviation"] == expected


def test_older_names_and_the_default_appear_only_in_the_contract() -> None:
    names = "|".join(LEGACY_ALIASES)
    lookup = re.compile(rf"""["'](?:{names})["']|get\(["']max_hosting_deviation["'],\s*\d""")
    # The roster loader's docstring shows the older file format.
    offenders = {
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.name not in {"config_contract.py", "roster_loader.py"} and lookup.search(path.read_text(encoding="utf-8"))
    }
    assert offenders == set()


def test_season_input_adapters_understand_older_names_the_same_way() -> None:
    def season(raw: dict[str, Any]):
        return normalize_raw_config(raw, origin=SourceRef("test", SourceKind.LIVE, datetime(2026, 9, 1, tzinfo=timezone.utc), "Europe/Oslo", fingerprint="x"), document="test")

    canonical, legacy = season(CANONICAL), season(LEGACY)
    assert (legacy.start_date, legacy.age_groups, legacy.age_group_params, legacy.teams) == (
        canonical.start_date, canonical.age_groups, canonical.age_group_params, canonical.teams
    )
    assert set(legacy.rules) - set(canonical.rules) == {ALIASES_USED_KEY}
