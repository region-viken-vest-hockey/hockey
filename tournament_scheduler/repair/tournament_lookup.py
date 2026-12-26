"""Find one tournament in a candidate by its canonical id."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional


def find_tournament(candidate: Mapping[str, Any], tournament_id: Any) -> Optional[Dict[str, Any]]:
    """The tournament with that id, or ``None`` when the candidate has none."""
    return next(
        (t for t in candidate.get("tournaments", []) if str(t.get("id")) == str(tournament_id)),
        None,
    )


def require_tournament(candidate: Mapping[str, Any], tournament_id: Any) -> Dict[str, Any]:
    """The tournament a repair is about to change; an option never names one that is gone."""
    tournament = find_tournament(candidate, tournament_id)
    if tournament is None:
        raise KeyError(f"unknown tournament: {tournament_id}")
    return tournament
