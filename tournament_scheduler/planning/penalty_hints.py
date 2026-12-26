"""Relax acceptance thresholds from an earlier attempt's weak scores."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional

from tournament_scheduler.participation.fairness_scoring import DEFAULT_FAIRNESS_THRESHOLDS
from tournament_scheduler.utils.progress import report_progress

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner

# score name, the fairness threshold it relaxes
_FAIRNESS_THRESHOLD_BY_SCORE = (
    ("diversity_score", "min_diversity_score"),
    ("pairwise_matchup_score", "min_pairwise_matchup_score"),
    ("month_balance_score", "min_month_balance_score"),
)


def normalize_penalty_hints(raw: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """Accept flat or structured planning hints and return numeric penalties."""
    if not isinstance(raw, dict):
        return {}
    if isinstance(nested := raw.get("penalty_hints"), dict):
        raw = nested

    normalized: Dict[str, float] = {}
    for key, value in raw.items():
        try:
            normalized[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return normalized


def relax_thresholds(planner: SeasonPlanner) -> None:
    """Loosen the limits behind each failed metric in ``planner.penalty_hints``."""
    hints = planner.penalty_hints
    log: List[str] = []
    host_score = hints.get("hosting_deviation_score")
    if host_score is not None and host_score < 100:
        old = planner.max_hosting_deviation
        planner.max_hosting_deviation = max(2, int(round(old * 1.5)))
        log.append(f"maks_vertskap_avvik: {old}→{planner.max_hosting_deviation} (score={host_score})")
    spread_score = hints.get("game_count_spread_score")
    if spread_score is not None and spread_score < 100:
        old = planner.max_game_count_spread
        planner.max_game_count_spread = max(4, int(round(old * 1.5)))
        log.append(f"maks_kamper_spredning: {old}→{planner.max_game_count_spread} (score={spread_score})")
    for score_key, threshold_key in _FAIRNESS_THRESHOLD_BY_SCORE:
        score = hints.get(score_key)
        if score is not None and score < 75:
            old_value = planner.fairness_thresholds.get(
                threshold_key, DEFAULT_FAIRNESS_THRESHOLDS.get(threshold_key, 0.75)
            )
            new_value = max(0.3, old_value * 0.7)
            planner.fairness_thresholds[threshold_key] = new_value
            log.append(f"{threshold_key}: {old_value:.2f}→{new_value:.2f} (score={score})")
    if log:
        report_progress(f"[penalty_hints] {', '.join(log)}")
