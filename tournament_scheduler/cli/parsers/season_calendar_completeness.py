"""Parsers for the checks between the club calendars and the season."""

from __future__ import annotations

import argparse

from .as_of import add_as_of


def add_season_calendar_completeness_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "audit-calendar-completeness",
        help=(
            "Read-only check that every tournament event in the club calendars is accounted for by the plan; "
            "exits 0 complete, 1 incomplete, 2 not checkable"
        ),
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force-refresh every configured calendar and audit that scrape without writing canonical state",
    )
    parser.add_argument("--input", default="input.xlsx", help="Workbook with the configured sources (with --refresh)")
    add_as_of(parser, "earlier events are reported but do not affect the verdict")
    parser.add_argument("--json", action="store_true", help="Print the stable audit report as JSON")

    agreement = season_sub.add_parser(
        "calendar-agreement",
        help=(
            "Read-only check that the season and the club calendars agree in both directions; "
            "exits 0 agree, 1 mismatch, 2 some tournaments could not be checked"
        ),
    )
    agreement.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    agreement.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    agreement.add_argument(
        "--refresh",
        action="store_true",
        help="Force-refresh every configured calendar and check that scrape without writing canonical state",
    )
    agreement.add_argument("--input", default="input.xlsx", help="Workbook with the configured sources (with --refresh)")
    add_as_of(agreement, "earlier tournaments count only when this season changes the published one")
    agreement.add_argument("--json", action="store_true", help="Print the stable report as JSON")

    review = season_sub.add_parser(
        "review-calendar-event",
        help="Record that one calendar event reported by audit-calendar-completeness is unrelated to the plan",
    )
    review.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    review.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    review.add_argument("--event", required=True, help="Event fingerprint from the audit, at least 12 characters")
    review.add_argument("--reason", required=True, help="Why the event is unrelated, or why the review is withdrawn")
    review.add_argument("--actor", default=None, help="Who reviewed the event")
    review.add_argument("--withdraw", action="store_true", help="Withdraw an earlier review so the event is reported again")
    review.add_argument("--expected-revision", default=None, help="Refuse when the canonical revision has changed")
    review.add_argument("--dry-run", action="store_true", help="Show the record without writing it")

    judge = season_sub.add_parser(
        "judge-calendar-events",
        help=(
            "List the calendar events that no rule could tie to a tournament, or record verdicts on them; "
            "later runs reuse a verdict until its facts change"
        ),
    )
    judge.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    judge.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    add_as_of(judge, "earlier tournaments are not asked about")
    judge.add_argument("--verdicts", default=None, help="JSON file with verdicts to record; without it the cases are listed")
    judge.add_argument("--judged-by", default=None, help="The model or person that judged the events (with --verdicts)")
    judge.add_argument("--actor", default=None, help="Who ran the command")
    judge.add_argument("--dry-run", action="store_true", help="Check the verdicts without writing them")
    judge.add_argument("--json", action="store_true", help="Print the cases or the result as JSON")
