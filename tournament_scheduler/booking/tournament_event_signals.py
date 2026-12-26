"""Whether one calendar event could plausibly be an RVV/miniputt tournament.

Relevance only: this never links an event to a planned tournament. The booking
assessment owns matching. An event is ruled out only for a stated reason, and an
event that merely *looks like* a tournament stays plausible, so an unknown title
cannot hide a missing tournament.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_availability import (
    CLASSIFICATION_SOURCE_CONFIGURED,
    classify_club_event_detailed,
)
from tournament_scheduler.booking.interval_facts import _parse_hhmm
from tournament_scheduler.booking.source_coverage import parse_assessment_date

PLAUSIBLE = "plausible"
UNRELATED = "unrelated"
UNIDENTIFIED = "unidentified"

SIGNAL_TOURNAMENT_TITLE = "title_names_a_tournament"
SIGNAL_PARTICIPANT_LIST = "title_lists_participating_teams"
SIGNAL_AGE_GROUP_BLOCK = "miniputt_age_group_with_tournament_length_weekend_block"
SIGNAL_GENERIC_COMPETITION = "title_names_an_unspecified_competition"

REASON_CONFIGURED = "configured_club_event_rule"
REASON_OTHER_ACTIVITY = "title_names_another_activity"
REASON_OTHER_AGE_GROUP = "title_names_only_other_age_groups"
REASON_COMPETITION_LENGTH = "unspecified_competition_outside_miniputt_tournament_length"
REASON_NO_SIGNAL = "no_tournament_indication"
REASON_UNLABELLED = "unlabelled_tournament_length_weekend_booking"

_TOURNAMENT_RE = re.compile(r"turnering|serierunde|minipu|\brvv\b", re.IGNORECASE)
_COMPETITION_RE = re.compile(r"cup\b|stevne|region(?:en)?\s+viken\s+vest", re.IGNORECASE)
_OTHER_ACTIVITY_RE = re.compile(
    r"kunstløp|bandy|kortbane|skøyteklubb|old\s?boys|old\s?timers|veteran|senior|kvinner|a-lag", re.IGNORECASE
)
# Broader than the matcher's age token: calendars write "U15A", "U18B" and "U14/15".
_ANY_AGE_RE = re.compile(r"\b(J?U)\s?(\d{1,2})", re.IGNORECASE)
_UNLABELLED_RE = re.compile(r"\W*(?:booking|booket|opptatt|reservert|busy)?\W*", re.IGNORECASE)
_CLOCK_RANGE_RE = re.compile(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}")
_MINIMUM_LISTED_TEAMS = 3


@dataclass(frozen=True)
class EventRelevance:
    """One event's relevance verdict with its deterministic reason."""

    verdict: str
    reason: str


def named_age_groups(title: str) -> set[str]:
    """Every age group in a title, also with a team letter such as ``U15A``."""

    return {f"{prefix.upper()}{int(number)}" for prefix, number in _ANY_AGE_RE.findall(title)}


def _duration_minutes(event: Mapping[str, Any]) -> int | None:
    start, end = _parse_hhmm(event.get("start")), _parse_hhmm(event.get("end"))
    return None if start is None or end is None else end - start


def _tournament_length_weekend_block(event: Mapping[str, Any], minimum_minutes: int) -> bool:
    day, duration = parse_assessment_date(event.get("date")), _duration_minutes(event)
    if day is None or duration is None or minimum_minutes <= 0:
        return False
    return day.weekday() >= 5 and duration >= minimum_minutes


def _could_be_one_tournament(event: Mapping[str, Any], shortest: int, longest: int) -> bool:
    """Unknown durations stay plausible; so does a slot up to two tournaments long."""

    duration = _duration_minutes(event)
    return duration is None or not longest or shortest <= duration <= 2 * longest


def event_relevance(event: Mapping[str, Any], *, ice_time_minutes: Mapping[str, Any]) -> EventRelevance:
    """Classify one normalized event; *ice_time_minutes* names the season's age groups."""

    club = str(event.get("club") or "")
    title = str(event.get("calendar_event") or event.get("title") or "")
    minutes = {str(age).upper(): int(value or 0) for age, value in ice_time_minutes.items()}
    number_by_age = {age: int(age.lstrip("JU")) for age in minutes if age.lstrip("JU").isdigit()}
    named_numbers = {int(number) for _, number in _ANY_AGE_RE.findall(title)}
    season_ages = {age for age, number in number_by_age.items() if number in named_numbers}
    other_ages_only = bool(named_numbers) and bool(number_by_age) and not season_ages
    lengths = [value for value in minutes.values() if value > 0]
    shortest, longest = min(lengths, default=0), max(lengths, default=0)

    # An event naming only older age groups is a league or regional event, even
    # when its title says "turnering".
    if other_ages_only:
        return EventRelevance(UNRELATED, REASON_OTHER_AGE_GROUP)
    if _TOURNAMENT_RE.search(title):
        return EventRelevance(PLAUSIBLE, SIGNAL_TOURNAMENT_TITLE)
    if season_ages and title.count(",") + 1 >= _MINIMUM_LISTED_TEAMS:
        return EventRelevance(PLAUSIBLE, SIGNAL_PARTICIPANT_LIST)
    _, _, classification_source = classify_club_event_detailed(club, title)
    if classification_source == CLASSIFICATION_SOURCE_CONFIGURED:
        return EventRelevance(UNRELATED, REASON_CONFIGURED)
    if _OTHER_ACTIVITY_RE.search(title):
        return EventRelevance(UNRELATED, REASON_OTHER_ACTIVITY)
    if _COMPETITION_RE.search(title):
        # A two-day cup or a one-hour regional session is not one miniputt slot.
        if not _could_be_one_tournament(event, shortest, longest):
            return EventRelevance(UNRELATED, REASON_COMPETITION_LENGTH)
        return EventRelevance(PLAUSIBLE, SIGNAL_GENERIC_COMPETITION)
    if season_ages and _tournament_length_weekend_block(event, min(minutes[age] for age in season_ages)):
        return EventRelevance(PLAUSIBLE, SIGNAL_AGE_GROUP_BLOCK)
    unlabelled = _UNLABELLED_RE.fullmatch(_CLOCK_RANGE_RE.sub("", title)) is not None
    if unlabelled and _tournament_length_weekend_block(event, shortest):
        return EventRelevance(UNIDENTIFIED, REASON_UNLABELLED)
    return EventRelevance(UNRELATED, REASON_NO_SIGNAL)
