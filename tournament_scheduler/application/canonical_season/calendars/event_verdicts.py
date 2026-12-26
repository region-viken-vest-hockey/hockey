"""Ask, store and apply judgements on whether a calendar event is a planned tournament.

Storing a verdict never changes a tournament by itself. ``follow_calendar`` applies it
through the ordinary booking confirmation, with all of that confirmation's checks, so a
verdict can say what an event is but never waive a rule.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.calendar_event_verdicts import (
    CALENDAR_EVENT_VERDICTS_KEY,
    SAME,
    VERDICTS,
    calendar_event_questions,
)
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.state import canonical_state_revision

from ..shared import _append_decision_history, _now_iso, _operator_identity, _resolve_plan_problem
from .agreement import season_calendar_agreement
from .completeness import calendar_completeness_audit
from .follow_calendar import follow_calendar

QUESTIONS_SCHEMA_VERSION = 1
_FIELDS = ("tournament_id", "event_fingerprint", "basis", "verdict", "reason")


def calendar_questions(service: Any, *, season: str, as_of: date | None = None) -> dict[str, Any]:
    """Every tournament the rules could not find in its stored calendar, with the events to judge."""

    day = as_of or date.today()
    snapshot = service.load(season)
    report = season_calendar_agreement(service, season=season, as_of=day)
    audit = calendar_completeness_audit(service, season=season, as_of=day)
    plan = snapshot.schedule.get("plan") or {}
    cases = calendar_event_questions(
        outcomes=[*report["mismatches"], *report["unverified"]],
        events=audit["events"],
        tournaments={str(row.get("id") or ""): row for row in plan.get("tournaments") or []},
        decisions=snapshot.decisions,
        problem=_resolve_plan_problem(snapshot.schedule, None, snapshot.decisions),
    )
    return {
        "schema_version": QUESTIONS_SCHEMA_VERSION,
        "season": season,
        "canonical_state_revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
        "open_count": sum(1 for case in cases if case["open"]),
        "allowed_verdicts": list(VERDICTS),
        "verdict_fields": list(_FIELDS),
        "cases": cases,
    }


def record_calendar_verdicts(
    service: Any,
    *,
    season: str,
    verdicts: Iterable[Mapping[str, Any]],
    judged_by: str,
    actor: str | None = None,
    as_of: date | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Store verdicts on current questions and let the plan follow those that say "same".

    All verdicts are checked before any is stored. One that answers other facts than the
    current ones, or an event that is not a candidate, refuses the whole set.
    """

    if not judged_by.strip():
        raise SeasonStateError("Name who or what judged the events (--judged-by)")
    questions = calendar_questions(service, season=season, as_of=as_of)
    now, resolved_actor = _now_iso(), _operator_identity(actor)
    records = _validated(verdicts, questions["cases"], judged_by=judged_by.strip(), now=now)
    snapshot = service.load(season)
    if canonical_state_revision(snapshot.schedule, snapshot.decisions) != questions["canonical_state_revision"]:
        raise SeasonStateError("The season changed while the verdicts were checked; run the command again")
    if dry_run:
        return {"season": season, "dry_run": True, "recorded": records, "followed_calendar": None}

    replaced = {(row["tournament_id"], row["event_fingerprint"]) for row in records}
    kept = [
        dict(row)
        for row in snapshot.decisions.get(CALENDAR_EVENT_VERDICTS_KEY) or []
        if (row["tournament_id"], row["event_fingerprint"]) not in replaced
    ]
    updated = {**snapshot.decisions, CALENDAR_EVENT_VERDICTS_KEY: [*kept, *records], "updated_at": now}
    for row in records:
        _append_decision_history(
            updated, event="record_calendar_event_verdict", tournament_id=row["tournament_id"], actor=resolved_actor,
            now=now, note=row["reason"], details={key: row[key] for key in ("event_fingerprint", "verdict", "judged_by")},
        )
    service._commit(snapshot.with_decisions(updated))
    followed = follow_calendar(
        service, season=season, actor=actor, note=f"The calendar event was judged to be this tournament by {judged_by}",
        only={row["tournament_id"] for row in records if row["verdict"] == SAME},
    )
    return {"season": season, "dry_run": False, "recorded": records, "followed_calendar": followed}


def _validated(
    verdicts: Iterable[Mapping[str, Any]], cases: Iterable[Mapping[str, Any]], *, judged_by: str, now: str
) -> list[dict[str, Any]]:
    asked = {
        (case["tournament"]["tournament_id"], candidate["event_fingerprint"]): (case["tournament"], candidate)
        for case in cases
        for candidate in case["candidates"]
    }
    # A stored "same" that is not applied yet takes part in the one-to-one check too.
    settled = {pair: candidate["verdict"]["verdict"] for pair, (_, candidate) in asked.items() if candidate["verdict"]}
    records: list[dict[str, Any]] = []
    for number, given in enumerate(verdicts, start=1):
        row = {field: str(given.get(field) or "").strip() for field in _FIELDS} if isinstance(given, Mapping) else {}
        missing = [field for field in _FIELDS if not row.get(field)]
        if missing:
            raise SeasonStateError(f"Verdict {number} lacks {', '.join(missing)}")
        if row["verdict"] not in VERDICTS:
            raise SeasonStateError(f"Verdict {number} must be one of {', '.join(VERDICTS)}, not '{row['verdict']}'")
        pair = (row["tournament_id"], row["event_fingerprint"])
        if pair not in asked:
            raise SeasonStateError(f"Verdict {number}: event {pair[1][:12]} is not a current question for {pair[0]}")
        tournament, candidate = asked[pair]
        if candidate["basis"] != row["basis"]:
            raise SeasonStateError(f"Verdict {number} for {pair[0]} answers facts that have changed; list the questions again")
        if any((other["tournament_id"], other["event_fingerprint"]) == pair for other in records):
            raise SeasonStateError(f"Verdict {number} repeats {pair[0]} and event {pair[1][:12]}")
        settled[pair] = row["verdict"]
        event = {key: candidate[key] for key in ("club", "date", "start", "end", "title")}
        records.append({**row, "judged_by": judged_by, "judged_at": now, "facts": {"tournament": tournament, "event": event}})
    if not records:
        raise SeasonStateError("The file has no verdicts")
    same = [pair for pair, verdict in settled.items() if verdict == SAME]
    for index, what in enumerate(("tournament", "event")):
        values = [pair[index] for pair in same]
        if repeated := sorted({value for value in values if values.count(value) > 1}):
            raise SeasonStateError(f"'{SAME}' may be given once for each {what}: {', '.join(value[:12] for value in repeated)}")
    return records


__all__ = ["calendar_questions", "record_calendar_verdicts"]
