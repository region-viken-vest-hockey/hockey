"""Physical encoding of the calendar facts inside ``schedule.json``.

The logical schedule keeps the complete calendar problem under
``verification_context.problem`` (every verifier, audit and export reads it
there). On disk the large event/busy-date arrays are replaced by a short
``calendar_sequences`` reference into the same content-addressed chunk archive
the replaced-snapshot archive uses, so unchanged events are stored once and a
refresh only rewrites the chunks it changed. The refresh history
(``verification_context.calendar_evidence_history``) is stored the same way, one
chunk per replaced record, so it never makes ``schedule.json`` grow.

The encoding is invisible above the persistence boundary: the logical payload,
its fingerprints and the canonical revision are unchanged, and an old inline
``schedule.json`` is read as-is (dual read).
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from tournament_scheduler.infrastructure.canonical_calendar_chunks import (
    restore_calendar_sequences,
    restore_records,
    split_calendar_sequences,
    split_records,
)

SEQUENCES_KEY = "calendar_sequences"
HISTORY_KEY = "calendar_evidence_history"
HISTORY_INDEX_KEY = "calendar_evidence_history_index"


def externalize_schedule_calendar(
    schedule: Mapping[str, Any],
) -> tuple[Mapping[str, Any], dict[str, bytes]]:
    """Return the on-disk schedule and the immutable chunk files it references."""

    context = schedule.get("verification_context")
    if not isinstance(context, Mapping):
        return schedule, {}
    stored = dict(context)
    files: dict[str, bytes] = {}
    problem = context.get("problem")
    if isinstance(problem, dict) and SEQUENCES_KEY not in problem:
        inline, sequences, chunks = split_calendar_sequences(problem)
        if sequences:
            inline[SEQUENCES_KEY] = sequences
            stored["problem"] = inline
            files.update(chunks)
    history = context.get(HISTORY_KEY)
    if isinstance(history, list) and history and HISTORY_INDEX_KEY not in context:
        del stored[HISTORY_KEY]
        stored[HISTORY_INDEX_KEY], chunks = split_records(history)
        files.update(chunks)
    if not files:
        return schedule, {}
    return {**schedule, "verification_context": stored}, files


def inline_schedule_calendar(schedule: dict[str, Any], read_chunk: Callable[[str], bytes]) -> dict[str, Any]:
    """Restore the logical schedule from its on-disk form; inline schedules pass through."""

    context = schedule.get("verification_context")
    if not isinstance(context, Mapping):
        return schedule
    restored = dict(context)
    problem = context.get("problem")
    if isinstance(problem, dict) and SEQUENCES_KEY in problem:
        restored["problem"] = {key: value for key, value in problem.items() if key != SEQUENCES_KEY}
        restore_calendar_sequences(restored["problem"], problem[SEQUENCES_KEY], read_chunk)
    if HISTORY_INDEX_KEY in context:
        if HISTORY_KEY in context:
            raise ValueError("Calendar evidence history is stored both inline and by reference")
        restored[HISTORY_KEY] = restore_records(restored.pop(HISTORY_INDEX_KEY), read_chunk)
    schedule["verification_context"] = restored
    return schedule
