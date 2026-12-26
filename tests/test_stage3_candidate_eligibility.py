"""Only legal Stage 3 candidates compete, and half-season shortages stay visible.

The objective numbers are pinned so an illegal proposal is strictly better on every one of them;
legality itself is decided by the real verifier on frozen candidates.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tournament_scheduler.planning.contract import score_candidate, verify_candidate
from tournament_scheduler.scoring.quality_objectives import quality_objective_vector
from tournament_scheduler.stage3 import pareto_search

U11 = "U11"


def _teams(*names: str) -> list[dict[str, Any]]:
    return [{"club": name.split()[0], "label": name, "age_group": U11} for name in names]


def _tournament(t_id: str, day: str, teams: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": t_id, "date": day, "arena": "Arena", "age_group": U11, "host_club": teams[0]["club"],
        "start_time": "10:00", "teams": teams,
        "games": [
            {"home": a["label"], "away": b["label"], "parallel_slot": 0, "round_number": 1}
            for i, a in enumerate(teams) for b in teams[i + 1:]
        ],
    }


def _legal(name: str) -> dict[str, Any]:
    teams = _teams("Jar 1", "Jutul 1", "Holmen 1", "Kongsberg 1")
    return {
        "schema_version": 1, "name": name,
        "tournaments": [_tournament("t1", "2026-01-10", teams), _tournament("t2", "2026-02-14", teams)],
    }


def _illegal(name: str) -> dict[str, Any]:
    """The same teams play two tournaments on one day."""
    candidate = copy.deepcopy(_legal(name))
    candidate["tournaments"][1]["date"] = candidate["tournaments"][0]["date"]
    return candidate


def _search(monkeypatch, proposals: list[tuple[dict[str, Any], dict[str, float]]], **kwargs: Any) -> dict[str, Any]:
    """Run the archive over fixed *proposals*, one per epoch, with pinned objective vectors."""
    vectors = {candidate["name"]: vector for candidate, vector in proposals}
    worst = {"a": 99.0, "b": 99.0}
    monkeypatch.setattr(
        pareto_search, "optimize_candidate", lambda _candidate, _problem=None, *, seed=0, **_kwargs: proposals[seed][0]
    )
    monkeypatch.setattr(
        "tournament_scheduler.planning.contract.score_candidate",
        lambda candidate, *_args, **_kwargs: {"name": candidate["name"]},
    )
    monkeypatch.setattr(pareto_search, "objective_vector", lambda score: vectors.get(score["name"], worst))
    return pareto_search.optimize_candidate_pareto(
        _legal("baseline"), seed=0, weight_vectors=[{} for _ in proposals], **kwargs
    )


def _kept(result: dict[str, Any]) -> list[str]:
    return sorted(entry["candidate"]["name"] for entry in result["candidates"])


def test_fixture_legality_is_decided_by_the_real_verifier() -> None:
    assert verify_candidate(_legal("legal"))["ok"]
    assert not verify_candidate(_illegal("illegal"))["ok"]


@pytest.mark.parametrize("illegal_first", [True, False])
def test_dominating_illegal_candidate_never_removes_a_legal_one(monkeypatch, illegal_first: bool) -> None:
    proposals = [(_legal("legal"), {"a": 5.0, "b": 5.0}), (_illegal("illegal"), {"a": 0.0, "b": 0.0})]
    result = _search(monkeypatch, proposals[::-1] if illegal_first else proposals)

    assert _kept(result) == ["legal"]
    rejected = [s for s in result["search_summary"]["epoch_summaries"] if not s["admitted_to_archive"]]
    assert len(rejected) == 1
    assert rejected[0]["verify_result"]["violations"]


def test_illegal_candidate_never_takes_a_slot_when_the_archive_is_cut(monkeypatch) -> None:
    """The illegal proposals hold the extremes, which are what the cut prefers to keep."""
    result = _search(
        monkeypatch,
        [
            (_illegal("illegal-a"), {"a": 0.0, "b": 9.0}),
            (_legal("legal-a"), {"a": 1.0, "b": 8.0}),
            (_legal("legal-mid"), {"a": 4.0, "b": 4.0}),
            (_legal("legal-b"), {"a": 8.0, "b": 1.0}),
            (_illegal("illegal-b"), {"a": 9.0, "b": 0.0}),
        ],
        max_archive_size=2,
    )

    assert _kept(result) == ["legal-a", "legal-b"]


def _season(attendance: dict[str, list[str]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A season where each named team attends the given days, with a target of two per half."""
    by_day: dict[str, list[str]] = {}
    for name, days in attendance.items():
        for day in days:
            by_day.setdefault(day, []).append(name)
    candidate = {
        "schema_version": 1,
        "tournaments": [_tournament(f"t-{day}", day, _teams(*names)) for day, names in sorted(by_day.items())],
    }
    problem = {
        "start_date": "2025-09-01", "end_date": "2026-06-30", "parallel_games": {},
        "teams": [dict(team, target_tournament_count=None) for team in _teams(*attendance)],
        "participation_targets_by_age_group": {U11: {"before_christmas": 2, "after_christmas": 2}},
    }
    return candidate, problem


AUTUMN = ["2025-10-04", "2025-10-18", "2025-11-08"]
SPRING = ["2026-01-10", "2026-02-07", "2026-03-07"]


def _vector(attendance: dict[str, list[str]]) -> dict[str, float]:
    candidate, problem = _season(attendance)
    return quality_objective_vector(score_candidate(candidate, problem=problem))


def test_equal_season_shortage_with_a_worse_half_is_a_worse_vector() -> None:
    clubs = ("Jar 1", "Jutul 1", "Holmen 1", "Kongsberg 1")
    balanced = _vector({club: AUTUMN[:2] + SPRING[:1] for club in clubs})
    lopsided = _vector({club: AUTUMN[:3] for club in clubs})

    assert balanced["participation_season_deviation"] == lopsided["participation_season_deviation"] > 0
    assert balanced["participation_half_deviation"] < lopsided["participation_half_deviation"]
    assert balanced["participation_max_team_half_deviation"] < lopsided["participation_max_team_half_deviation"]


def test_uneven_split_between_one_clubs_teams_is_not_counted_as_a_half_shortage() -> None:
    others = {"Jutul 1": AUTUMN[:2] + SPRING[:2], "Holmen 1": AUTUMN[:2] + SPRING[:2]}
    uneven = _vector({"Jar 1": AUTUMN[:3] + SPRING[:2], "Jar 2": AUTUMN[:1] + SPRING[:2], **others})

    assert uneven["participation_half_deviation"] == 0.0
    assert uneven["participation_season_deviation"] == 0.0
