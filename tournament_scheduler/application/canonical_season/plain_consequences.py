"""What a change makes worse for a team, in words that need no knowledge of the planner."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.participation.team_schedule_quality import PARTICIPATION_COUNT_CHANGED

_TEXT = {
    "temporal_coverage_materially_worse": "its longest break goes from {before} to {after} days",
    "more_gaps_under_7_days": "tournaments less than a week apart: {before}, now {after}",
    "more_gaps_under_14_days": "tournaments less than two weeks apart: {before}, now {after}",
    "more_unavoidable_back_to_back_days": "it plays more often two days in a row",
    "more_unavoidable_consecutive_weekends": "it plays more often two weekends in a row",
    "more_concentrated_club_exposure": "it meets {club} in a larger share of its games",
    "travel_materially_worse": "it travels further: {before_km} km, now {after_km} km",
}


def other_consequences(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each reviewed consequence of a batch *report* beyond a changed number of tournaments."""

    rows: list[dict[str, Any]] = []
    for item in report["verdict"]["review"]["consequences"]:
        code = str(item["code"])
        if code == PARTICIPATION_COUNT_CHANGED:
            continue
        analysis = report["team_consequences"].get(item["consequence"]) or {}
        for detail in analysis.get("material_regressions") or []:
            if detail.get("code") == code:
                rows.append({**{key: item[key] for key in ("club", "team", "age_group", "code")},
                             "text": _text(code, detail)})
    return list({(row["club"], row["team"], row["age_group"], row["text"]): row for row in rows}.values())


def _text(code: str, detail: Mapping[str, Any]) -> str:
    values = {key: round(value) if isinstance(value, float) else value for key, value in detail.items()}
    try:
        return _TEXT[code].format_map(values)
    except KeyError:
        return code.replace("_", " ")


__all__ = ["other_consequences"]
