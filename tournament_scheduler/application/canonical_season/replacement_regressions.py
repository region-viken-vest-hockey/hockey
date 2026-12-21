"""Which schedule regressions a deliberate participant substitution may ignore."""

from __future__ import annotations

from typing import Any, Mapping


def replacement_regressions(team_key: str, analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the material regressions that still block for one replaced/added team.

    ``team_key`` is ``"removed_team"`` or ``"added_team"``. A substitution
    deliberately lowers the displaced team's count and raises the incoming
    team's, so those directional count changes are not regressions; every other
    material regression stays blocking.
    """

    regressions: list[dict[str, Any]] = []
    for regression in analysis.get("material_regressions", []) or []:
        code = str((regression or {}).get("code") or "")
        if code == "participation_count_changed":
            before_count = int((regression or {}).get("before") or 0)
            after_count = int((regression or {}).get("after") or 0)
            if team_key == "removed_team" and after_count < before_count:
                continue
            if team_key == "added_team" and after_count > before_count:
                continue
        if code == "travel_materially_worse" and team_key == "added_team":
            # The incoming team intentionally gains a tournament; report the
            # travel increase but do not treat the added trip as a regression.
            continue
        regressions.append(dict(regression))
    return regressions
