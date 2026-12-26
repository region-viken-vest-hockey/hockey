"""Read-only view of what the last ``build_plan`` call found."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Tuple


class PlannerResults:
    """Warnings, unresolved work and timings, copied so callers cannot edit them."""

    _baseline_timings: Dict[str, float]
    _collisions: List[Tuple[date, str, str]]
    _arena_day_collisions: List[Dict[str, str]]
    _fallback_host_substitutions: List[Tuple[date, str, str, str]]
    _club_load_warnings: List[Tuple[str, str, str, int]]
    _hosting_warnings: List[str]
    _unresolved_hosting_obligations: List[Dict[str, Any]]
    _unresolved_external_conflicts: List[Dict[str, str]]
    _unresolved_participation_shortfalls: List[Dict[str, str]]
    _unresolved_tournament_placements: List[Dict[str, Any]]
    _tournament_participations_by_half: Dict[str, Dict[str, int]]
    _game_count_warnings: List[Tuple[str, int, int, str]]
    _per_team_share_warnings: List[Tuple[str, str, str, int, float]]
    _club_cap_overrides: int
    _feasibility_warnings: List[str]
    _month_load_warnings: List[Tuple[int, int, int, float, float]]

    @property
    def baseline_timings(self) -> Dict[str, float]:
        """Wall-clock seconds per build phase."""
        return dict(self._baseline_timings)

    @property
    def collisions(self) -> List[Tuple[date, str, str]]:
        return getattr(self, "_collisions", [])

    @property
    def fallback_host_substitutions(self) -> List[Tuple[date, str, str, str]]:
        return getattr(self, "_fallback_host_substitutions", [])

    @property
    def club_load_warnings(self) -> List[Tuple[str, str, str, int]]:
        return list(self._club_load_warnings)

    @property
    def hosting_warnings(self) -> List[str]:
        return list(self._hosting_warnings)

    @property
    def unresolved_hosting_obligations(self) -> List[Dict[str, str]]:
        return list(self._unresolved_hosting_obligations)

    @property
    def unresolved_external_conflicts(self) -> List[Dict[str, str]]:
        return list(self._unresolved_external_conflicts)

    @property
    def unresolved_participation_shortfalls(self) -> List[Dict[str, str]]:
        return list(self._unresolved_participation_shortfalls)

    @property
    def unresolved_tournament_placements(self) -> List[Dict[str, Any]]:
        return list(self._unresolved_tournament_placements)

    @property
    def tournament_participations_by_half(self) -> Dict[str, Dict[str, int]]:
        """Per-team participation counts for each half.

        Reported apart from the season-wide count so a half that misses its
        own target stays visible when the other half makes up for it.
        """
        return {period: dict(counts) for period, counts in self._tournament_participations_by_half.items()}

    @property
    def game_count_warnings(self) -> List[Tuple[str, int, int, str]]:
        return list(self._game_count_warnings)

    @property
    def per_team_share_warnings(self) -> List[Tuple[str, str, str, int, float]]:
        return list(self._per_team_share_warnings)

    @property
    def club_cap_overrides(self) -> int:
        return self._club_cap_overrides

    @property
    def feasibility_warnings(self) -> List[str]:
        return list(self._feasibility_warnings)

    @property
    def month_load_warnings(self) -> List[Tuple[int, int, int, float, float]]:
        return list(self._month_load_warnings)
