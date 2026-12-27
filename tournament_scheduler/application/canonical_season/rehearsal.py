"""Run a canonical mutation all the way to the write, without writing.

A preview that repeats the checks of its apply goes wrong as soon as the apply gets another check.
Running the apply itself, with a service that saves nothing, cannot disagree with it.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError


def refusal_of(apply: Callable[..., Any], service: Any, **request: Any) -> str | None:
    """Return why ``apply`` would refuse this request, or ``None`` when it would write it."""

    rehearsal = copy.copy(service)
    rehearsal.write_gate = lambda: None
    rehearsal._commit = lambda snapshot, **_options: snapshot
    try:
        apply(rehearsal, **request)
    except SeasonStateError as error:
        return str(error)
    return None


__all__ = ["refusal_of"]
