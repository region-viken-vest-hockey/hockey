"""Focused contracts for bounded lexicographic CP-SAT solving."""

from __future__ import annotations

from types import SimpleNamespace
from collections.abc import Sequence
from typing import Any

import pytest

pytest.importorskip("ortools", reason="OR-Tools is the optional cpsat extra")
from ortools.sat.python import cp_model

import tournament_scheduler.stage3.cpsat_lexicographic as lexicographic
from tournament_scheduler.stage3.cpsat_budget import SolveBudget


class _Model:
    def Minimize(self, _expression: Any) -> None:
        pass

    def Add(self, _constraint: Any) -> None:
        pass

    def ClearHints(self) -> None:
        pass

    def AddHint(self, _variable: Any, _value: int) -> None:
        pass


class _Solver:
    def __init__(self, statuses: Sequence[Any], clock: list[float] | None = None) -> None:
        self.parameters = SimpleNamespace(max_time_in_seconds=0.0)
        self._statuses = iter(statuses)
        self._clock = clock
        self.budgets: list[float] = []

    def Solve(self, _model: Any) -> Any:
        budget = float(self.parameters.max_time_in_seconds)
        self.budgets.append(budget)
        if self._clock is not None:
            self._clock[0] += budget
        return next(self._statuses)

    def StatusName(self, status: Any) -> str:
        return cp_model.CpSolver().StatusName(status)

    def ObjectiveValue(self) -> float:
        return 3.0

    def BestObjectiveBound(self) -> float:
        return 1.2

    def Value(self, _variable: Any) -> int:
        return 0


def _solve(solver: _Solver, *, budget: float = 1.0) -> tuple[int, dict[str, float], list[dict[str, Any]]]:
    values: dict[str, float] = {}
    diagnostics: list[dict[str, Any]] = []
    status = lexicographic.solve_lexicographic(
        _Model(),
        solver,
        {"x": object()},
        [("first", [1]), ("second", [1])],
        values,
        diagnostics,
        SolveBudget(budget),
    )
    return status, values, diagnostics


def test_feasible_earlier_tier_prevents_claiming_lexicographic_optimality(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lexicographic, "perf_counter", lambda: 0.0)
    status, values, diagnostics = _solve(_Solver([cp_model.FEASIBLE, cp_model.OPTIMAL]))

    assert status == cp_model.FEASIBLE
    assert values == {"first": 3.0, "second": 3.0}
    assert [tier["status"] for tier in diagnostics] == ["FEASIBLE", "OPTIMAL"]
    # Every goal counts whole things, so a bound of 1.2 proves 2.
    assert [tier["proven_bound"] for tier in diagnostics] == [2, 2]


def test_all_tiers_share_one_total_wall_clock_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    monkeypatch.setattr(lexicographic, "perf_counter", lambda: clock[0])
    solver = _Solver([cp_model.OPTIMAL] * 3, clock)
    diagnostics: list[dict[str, Any]] = []

    status = lexicographic.solve_lexicographic(
        _Model(),
        solver,
        {"x": object()},
        [("first", [1]), ("second", [1]), ("third", [1])],
        {},
        diagnostics,
        SolveBudget(0.2),
    )

    assert status == cp_model.OPTIMAL
    assert sum(solver.budgets) == pytest.approx(0.2)
    assert clock[0] == pytest.approx(0.2)
    assert all(tier["budget_seconds"] < 0.1 for tier in diagnostics)


class _WorkSolver(_Solver):
    """Uses half of each tier's work allowance; *wall_time* is what the clock says."""

    def __init__(self, statuses: Sequence[Any], wall_time: float) -> None:
        super().__init__(statuses)
        self.parameters.max_deterministic_time = 0.0
        self.work: list[float] = []
        self._wall_time = wall_time

    def Solve(self, _model: Any) -> Any:
        self.work.append(float(self.parameters.max_deterministic_time))
        return next(self._statuses)

    def WallTime(self) -> float:
        return self._wall_time

    def ResponseProto(self) -> Any:
        return SimpleNamespace(deterministic_time=self.work[-1] / 2)


def _solve_work(solver: _WorkSolver) -> tuple[int, list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    status = lexicographic.solve_lexicographic(
        _Model(), solver, {"x": object()}, [("first", [1]), ("second", [1])], {}, diagnostics, SolveBudget(100.0, 4.0)
    )
    return status, diagnostics


def test_work_budget_is_split_by_work_and_never_by_elapsed_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow machine must give every tier the same allowance as a fast one."""
    clock = iter([0.0, 1.0, 60.0])
    monkeypatch.setattr(lexicographic, "perf_counter", lambda: next(clock))
    solver = _WorkSolver([cp_model.FEASIBLE, cp_model.OPTIMAL], wall_time=1.0)

    status, _diagnostics = _solve_work(solver)

    assert status == cp_model.FEASIBLE
    # Half of 4.0, then everything the first tier left.
    assert solver.work == [pytest.approx(2.0), pytest.approx(3.0)]


def test_answer_cut_short_by_the_clock_is_discarded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lexicographic, "perf_counter", lambda: 0.0)
    solver = _WorkSolver([cp_model.FEASIBLE, cp_model.OPTIMAL], wall_time=100.0)

    status, diagnostics = _solve_work(solver)

    assert status == cp_model.UNKNOWN
    assert diagnostics[-1]["stopped_by"] == "wall_clock"
