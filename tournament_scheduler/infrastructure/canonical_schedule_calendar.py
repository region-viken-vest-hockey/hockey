"""Physical encoding of the calendar facts inside ``schedule.json``.

The logical schedule keeps the complete calendar problem under
``verification_context.problem`` (every verifier, audit and export reads it
there). On disk the large event/busy-date arrays are replaced by a short
``calendar_sequences`` reference into the same content-addressed chunk archive
the replaced-snapshot archive uses, so unchanged events are stored once and a
refresh only rewrites the chunks it changed.

The encoding is invisible above the persistence boundary: the logical payload,
its fingerprints and the canonical revision are unchanged, and an old inline
``schedule.json`` is read as-is (dual read).
"""

from __future__ import annotations

import copy
from typing import Any, Callable, Mapping

from tournament_scheduler.infrastructure.canonical_calendar_chunks import (
    restore_calendar_sequences,
    split_calendar_sequences,
)

SEQUENCES_KEY = "calendar_sequences"


def _problem(schedule: Mapping[str, Any]) -> Any:
    context = schedule.get("verification_context")
    return context.get("problem") if isinstance(context, Mapping) else None


def externalize_schedule_calendar(
    schedule: Mapping[str, Any],
) -> tuple[Mapping[str, Any], dict[str, bytes]]:
    """Return the on-disk schedule and the immutable chunk files it references."""

    problem = _problem(schedule)
    if not isinstance(problem, dict) or SEQUENCES_KEY in problem:
        return schedule, {}
    inline, sequences, files = split_calendar_sequences(problem)
    if not sequences:
        return schedule, {}
    inline[SEQUENCES_KEY] = sequences
    encoded = dict(schedule)
    encoded["verification_context"] = {**schedule["verification_context"], "problem": inline}
    return encoded, files


def inline_schedule_calendar(schedule: dict[str, Any], read_chunk: Callable[[str], bytes]) -> dict[str, Any]:
    """Restore the logical schedule from its on-disk form; inline schedules pass through."""

    problem = _problem(schedule)
    if not isinstance(problem, dict) or SEQUENCES_KEY not in problem:
        return schedule
    restored = copy.copy(problem)
    sequences = restored.pop(SEQUENCES_KEY)
    restore_calendar_sequences(restored, sequences, read_chunk)
    schedule["verification_context"] = {**schedule["verification_context"], "problem": restored}
    return schedule
