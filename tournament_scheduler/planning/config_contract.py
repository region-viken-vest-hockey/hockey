"""The one planning-configuration shape Stage 1 hands to every later stage.

Field names are snake_case. Older camelCase names are understood only by
:func:`canonicalize_config`, which the input parsers call before anything else reads
the values; later stages never look for them. Each setting carries where its value
came from: ``configured``, ``default``, ``not_set`` or ``alias:<old name>``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

PLANNING_CONFIG_SCHEMA_VERSION = 1

#: The default for each setting the workbook may leave out. No other module repeats these.
DEFAULT_MAX_HOSTING_DEVIATION = 1

#: Older structured-file names, readable for compatibility. The workbook does not document them.
LEGACY_ALIASES: dict[str, str] = {
    "startDate": "start_date",
    "endDate": "end_date",
    "ageGroups": "age_groups",
    "parallelGames": "parallel_games",
    "roundLengthMinutes": "round_length_minutes",
    "roundsPerTournament": "rounds_per_tournament",
    "iceTimeMinutes": "ice_time_minutes",
    "maxHostingDeviation": "max_hosting_deviation",
    "maxHostingDaysPerMonth": "max_hosting_days_per_month",
}

#: Records which aliases an input used, so provenance survives parsing. Absent for canonical input.
ALIASES_USED_KEY = "config_aliases_used"

#: Every field Stage 1 understands, including the two it rejects with an explanation.
KNOWN_CONFIG_FIELDS = frozenset(LEGACY_ALIASES.values()) | {
    "teams",
    "sources",
    "target_tournament_count",
    "deltakelser_per_lag",
    "participation_targets_by_age_group",
    "rotatable_participant_pools",
    "fairness_thresholds",
    "ice_time_dir",
    ALIASES_USED_KEY,
}


def _unwrap(value: Any, alias: str) -> Any:
    """Turn the older ``{"U10": {"parallelGames": 3}}`` into ``{"U10": 3}``."""
    if not isinstance(value, Mapping):
        return value
    return {
        key: item[alias] if isinstance(item, Mapping) and set(item) == {alias} else item
        for key, item in value.items()
    }


def canonicalize_config(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Return *raw* with older names replaced by the canonical ones, warning for each.

    A canonical field always wins over its older name. Input without older names
    comes back unchanged.
    """
    result = {key: value for key, value in raw.items() if key not in LEGACY_ALIASES}
    used: dict[str, str] = {}
    for alias, name in LEGACY_ALIASES.items():
        if alias not in raw:
            continue
        if name in raw:
            logger.warning("Feltet '%s' er foreldet og ignoreres; '%s' er også oppgitt.", alias, name)
            continue
        logger.warning("Feltet '%s' er foreldet. Bruk '%s'.", alias, name)
        result[name] = _unwrap(raw[alias], alias)
        used[name] = alias
    if used:
        result[ALIASES_USED_KEY] = used
    return result


def max_hosting_deviation(config: Mapping[str, Any]) -> int:
    value = config.get("max_hosting_deviation")
    return DEFAULT_MAX_HOSTING_DEVIATION if value is None else value


@dataclass(frozen=True)
class PlanningConfig:
    """The effective planning settings, versioned and serializable with stable key order."""

    start_date: str | None
    end_date: str | None
    age_groups: list[str]
    teams: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    parallel_games: dict[str, int]
    rounds_per_tournament: dict[str, int]
    round_length_minutes: dict[str, int]
    ice_time_minutes: dict[str, int]
    max_hosting_deviation: int = DEFAULT_MAX_HOSTING_DEVIATION
    max_hosting_days_per_month: int | None = None
    participation_targets_by_age_group: dict[str, dict[str, int]] = field(default_factory=dict)
    rotatable_participant_pools: list[dict[str, Any]] = field(default_factory=list)
    fairness_thresholds: dict[str, float] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_inputs(cls, raw: Mapping[str, Any], computed: Mapping[str, Any]) -> "PlanningConfig":
        """Combine the parsed input with the values Stage 1 expanded into its checkpoint."""
        used = raw.get(ALIASES_USED_KEY) or {}

        def origin(name: str) -> str:
            if name in used:
                return f"alias:{used[name]}"
            if raw.get(name) is not None or computed.get(name) is not None:
                return "configured"
            return "default" if name == "max_hosting_deviation" else "not_set"

        names = [name for name in cls.__dataclass_fields__ if name != "provenance"]
        return cls(
            start_date=raw.get("start_date"),
            end_date=raw.get("end_date"),
            age_groups=raw.get("age_groups", []),
            teams=computed.get("teams", []),
            sources=raw.get("sources", []),
            parallel_games=raw.get("parallel_games", {}),
            rounds_per_tournament=raw.get("rounds_per_tournament", {}),
            round_length_minutes=computed.get("round_length_minutes", {}),
            ice_time_minutes=computed.get("ice_time_minutes", {}),
            max_hosting_deviation=max_hosting_deviation(raw),
            max_hosting_days_per_month=raw.get("max_hosting_days_per_month"),
            participation_targets_by_age_group=raw.get("participation_targets_by_age_group") or {},
            rotatable_participant_pools=raw.get("rotatable_participant_pools") or [],
            fairness_thresholds=computed.get("fairness_thresholds") or {},
            provenance={name: origin(name) for name in names},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the mapping later stages read. Unset optional settings are left out."""
        optional = {
            "max_hosting_days_per_month",
            "participation_targets_by_age_group",
            "rotatable_participant_pools",
            "fairness_thresholds",
        }
        values = {name: getattr(self, name) for name in self.__dataclass_fields__ if name != "provenance"}
        result = {name: value for name, value in values.items() if name not in optional or value not in (None, {}, [])}
        # Later stages fall back to the plan only when the input omitted the field.
        result["age_groups_from_input"] = self.provenance.get("age_groups", "not_set") != "not_set"
        result["planning_config"] = {
            "schema_version": PLANNING_CONFIG_SCHEMA_VERSION,
            "provenance": dict(sorted(self.provenance.items())),
        }
        return result


__all__ = [
    "ALIASES_USED_KEY",
    "DEFAULT_MAX_HOSTING_DEVIATION",
    "KNOWN_CONFIG_FIELDS",
    "LEGACY_ALIASES",
    "PLANNING_CONFIG_SCHEMA_VERSION",
    "PlanningConfig",
    "canonicalize_config",
    "max_hosting_deviation",
]
