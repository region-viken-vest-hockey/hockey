"""Compare one participation deviation before and after a repair."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Tuple

from tournament_scheduler.repair.capability import COVERAGE_BOUNDED_EXHAUSTED, COVERAGE_PROVEN_INFEASIBLE


def deviation_classification(deviation: Mapping[str, Any]) -> Dict[str, Any]:
    """Carry the deviation's own classification into a rejection entry.

    A bounded search that finds no improvement is a statement about the search
    budget, never proof of infeasibility: only a deviation the target model
    already classified ``proven_infeasible`` reports ``proven_infeasible`` here.
    """
    avoidability = str(deviation.get("avoidability") or "")
    payload: Dict[str, Any] = {
        "avoidability": avoidability,
        "proven_infeasible": avoidability == COVERAGE_PROVEN_INFEASIBLE,
    }
    if avoidability == COVERAGE_BOUNDED_EXHAUSTED:
        payload["note"] = (
            "bounded_search_exhausted is not proof of infeasibility; another targeted search may be requested"
        )
    return payload


def deviation_key(deviation: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        str(deviation.get("team") or ""),
        str(deviation.get("scope") or ""),
        str(deviation.get("club") or ""),
    )


def deviation_index(verification: Mapping[str, Any]) -> Dict[Tuple[str, str, str], Mapping[str, Any]]:
    return {deviation_key(deviation): deviation for deviation in verification.get("participation_deviations") or []}


def deviation_improves(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> bool:
    if before is None:
        return False
    if after is None:
        # The verifier no longer reports the deviation: it was resolved.
        return True
    return abs(int(after.get("deviation", 0))) < abs(int(before.get("deviation", 0)))
