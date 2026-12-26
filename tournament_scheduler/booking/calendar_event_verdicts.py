"""Judged answers to "is this calendar event our planned tournament?", and the open questions.

Fixed rules match most events. Clubs also change times and write titles that no rule
reads but any reader understands. Those cases become questions with a fixed set of facts,
an LLM or a person answers them, and the answer is stored. Everything after that is
deterministic: the plan, the calendar comparison and the publish gate read stored answers.

A verdict counts only while the facts it was given are unchanged. ``basis`` is a hash of
exactly those facts, so a new time, title, date, roster or plan makes the question open again.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.assessment_candidates import _assessment_age_tokens
from tournament_scheduler.booking.calendar_agreement import (
    AWAITING_HOST,
    CALENDAR_INCOMPLETE,
    DAY_NOT_READ,
    NOT_IN_CALENDAR,
    OTHER_SLOT,
    UNCLEAR_EVENT,
)
from tournament_scheduler.booking.calendar_completeness import AMBIGUOUS, MATCHED, UNMATCHED
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.booking.source_coverage import parse_assessment_date
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256

CALENDAR_EVENT_VERDICTS_KEY = "calendar_event_verdicts"

SAME = "same_tournament"
DIFFERENT = "different_event"
UNSURE = "unsure"
VERDICTS = (SAME, DIFFERENT, UNSURE)

# Outcomes of the calendar comparison that a readable event could still explain.
_ASKED_OUTCOMES = frozenset(
    {NOT_IN_CALENDAR, OTHER_SLOT, UNCLEAR_EVENT, AWAITING_HOST, CALENDAR_INCOMPLETE, DAY_NOT_READ}
)
_NEARBY_DAYS = 7
_REVIEWED = "reviewed_as_unrelated"


def tournament_question_facts(tournament: Mapping[str, Any], problem: Mapping[str, Any] | None) -> dict[str, Any]:
    interval = tournament_occupancy_interval_facts(tournament, problem)
    return {
        "tournament_id": str(tournament.get("id") or ""),
        "host_club": str(tournament.get("host_club") or ""),
        "arena": str(tournament.get("arena") or ""),
        "age_group": str(tournament.get("age_group") or ""),
        "date": interval["date"],
        "start": interval["start_time"],
        "end": interval["end_time"],
        "participating_clubs": sorted({str(team.get("club") or "") for team in tournament.get("teams") or []} - {""}),
    }


def event_question_facts(event: Mapping[str, Any]) -> dict[str, str]:
    return {
        "event_fingerprint": str(event.get("event_fingerprint") or event.get("fingerprint") or ""),
        **{key: str(event.get(key) or "") for key in ("club", "date", "start", "end")},
        "title": str(event.get("calendar_event") or event.get("title") or ""),
    }


def question_basis(tournament_facts: Mapping[str, Any], event_facts: Mapping[str, Any]) -> str:
    """The token a verdict must repeat, which proves what facts it answers."""

    return stable_payload_sha256({"tournament": dict(tournament_facts), "event": dict(event_facts)})


def current_verdict(
    decisions: Mapping[str, Any], tournament_facts: Mapping[str, Any], event_facts: Mapping[str, Any]
) -> dict[str, Any] | None:
    """The stored verdict on this pair, or ``None`` when there is none for these exact facts."""

    pair = (tournament_facts["tournament_id"], event_facts["event_fingerprint"])
    for record in decisions.get(CALENDAR_EVENT_VERDICTS_KEY) or []:
        if (record["tournament_id"], record["event_fingerprint"]) == pair:
            return dict(record) if record["basis"] == question_basis(tournament_facts, event_facts) else None
    return None


def judged_same(decisions: Mapping[str, Any], tournament_id: str, event_fingerprint: str) -> bool:
    """True when this exact event was judged to be this tournament."""

    return any(
        (record["tournament_id"], record["event_fingerprint"], record["verdict"])
        == (tournament_id, event_fingerprint, SAME)
        for record in decisions.get(CALENDAR_EVENT_VERDICTS_KEY) or []
    )


def judged_events(
    decisions: Mapping[str, Any],
    *,
    tournaments: Mapping[str, Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
    problem: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Tournament id -> the event that currently counts as judged to be it."""

    same = {
        record["event_fingerprint"]: record["tournament_id"]
        for record in decisions.get(CALENDAR_EVENT_VERDICTS_KEY) or []
        if record["verdict"] == SAME and record["tournament_id"] in tournaments
    }
    found: dict[str, dict[str, Any]] = {}
    for event in events if same else ():
        tournament_id = same.get(str(event.get("fingerprint") or ""))
        if tournament_id is None:
            continue
        facts = tournament_question_facts(tournaments[tournament_id], problem)
        if current_verdict(decisions, facts, event_question_facts(event)) is not None:
            found[tournament_id] = dict(event)
    return found


def calendar_event_questions(
    *,
    outcomes: Iterable[Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
    tournaments: Mapping[str, Mapping[str, Any]],
    decisions: Mapping[str, Any],
    problem: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """One case for each tournament the rules could not place, with every event that could be it.

    ``outcomes`` are the mismatches and unverified rows of the calendar comparison and
    ``events`` the rows of the completeness audit. ``open`` is false once every candidate
    has a current verdict.
    """

    rows = list(events)
    cases = []
    for outcome in outcomes:
        tournament = tournaments.get(str(outcome["tournament_id"]))
        if tournament is None or outcome["code"] not in _ASKED_OUTCOMES:
            continue
        facts = tournament_question_facts(tournament, problem)
        candidates = []
        for row in rows:
            if not _may_be_asked(row, facts):
                continue
            event = event_question_facts(row)
            verdict = current_verdict(decisions, facts, event)
            candidates.append({**event, "basis": question_basis(facts, event), "verdict": verdict})
        if candidates:
            cases.append(
                {
                    "tournament": facts,
                    "outcome": outcome["code"],
                    "candidates": candidates,
                    "open": any(item["verdict"] is None for item in candidates),
                }
            )
    return cases


def _may_be_asked(event: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
    """Rules that no verdict can override: host club, another tournament's event, another age group."""

    tournament_id = facts["tournament_id"]
    if event["club"] != facts["host_club"] or event["reason"] == _REVIEWED:
        return False
    if event["disposition"] == MATCHED and event["tournament_ids"] != [tournament_id]:
        return False
    ages = _assessment_age_tokens(event["title"])
    if ages and str(facts["age_group"]).upper() not in ages:
        return False
    if tournament_id in event["tournament_ids"] or event["date"] == facts["date"]:
        return True
    day, planned = parse_assessment_date(event["date"]), parse_assessment_date(facts["date"])
    return bool(
        event["disposition"] in (AMBIGUOUS, UNMATCHED)
        and day and planned and abs((day - planned).days) <= _NEARBY_DAYS
    )


__all__ = [
    "CALENDAR_EVENT_VERDICTS_KEY", "DIFFERENT", "SAME", "UNSURE", "VERDICTS", "calendar_event_questions",
    "current_verdict", "event_question_facts", "judged_events", "judged_same", "question_basis",
    "tournament_question_facts",
]
