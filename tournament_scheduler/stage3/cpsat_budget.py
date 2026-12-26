"""Budget of one Stage 3 CP-SAT solve.

A wall-clock limit stops the search at a point that depends on how busy the
machine is, so two runs of the same question can return different rosters. A
maintenance option is previewed in one process and reproduced in another, so it
is limited by CP-SAT's *work* counter (``max_deterministic_time``) instead: with
one worker and a fixed seed, the same question always stops at the same point.

The wall clock remains only as a safety stop for work-limited solves. When it
fires, the incumbent depends on the machine, so it is discarded and the solve
reports that its budget ran out. It never returns a different answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

# Generous on purpose: reaching it means that this machine cannot finish the
# requested work in a useful time.
WORK_SAFETY_SECONDS = 300.0


@dataclass(frozen=True)
class SolveBudget:
    """Wall-clock *seconds*, or *work* units with a wall-clock safety stop."""

    seconds: float
    work: Optional[float] = None

    @classmethod
    def of(cls, seconds: float, work: Optional[float]) -> "SolveBudget":
        return cls(seconds=float(seconds)) if work is None else cls(WORK_SAFETY_SECONDS, float(work))

    def share(self, groups: int) -> "SolveBudget":
        """An equal part of the total for each of *groups* solves."""
        parts = max(1, groups)
        return SolveBudget(self.seconds / parts, None if self.work is None else self.work / parts)

    def limit(self, solver: Any) -> None:
        solver.parameters.max_time_in_seconds = max(0.1, self.seconds)
        if self.work is not None:
            solver.parameters.max_deterministic_time = self.work


def stopped_by_wall_clock(solver: Any) -> bool:
    """Whether the last solve used up its wall-clock limit instead of its work."""
    return float(solver.WallTime()) >= float(solver.parameters.max_time_in_seconds)


def work_used(solver: Any) -> float:
    return float(solver.ResponseProto().deterministic_time)
