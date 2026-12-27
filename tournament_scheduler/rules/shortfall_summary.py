"""Headline summary for participation shortfalls.

Compact operator-facing status for the participation-shortfall rule. The exact
per-team rows are not changed here; they stay in the rule's detail rows.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.participation.played_periods import split_played, with_last_tournament_date
from tournament_scheduler.participation.shortages import club_shortages, count_by_avoidability, open_shortages
from tournament_scheduler.participation.targets import AVOIDABLE, OPERATOR_ACCEPTED, PROVEN_INFEASIBLE
from tournament_scheduler.planning.half import christmas_split_date


# Above this many per-team shortfalls the headline groups them by club, age group
# and period instead of naming each team. The exact per-team rows stay in the
# rule's detail rows for audit.
LISTED_SHORTFALL_LIMIT = 5
_SCOPE_LABELS = {"before_christmas": " før jul", "after_christmas": " etter jul"}


def split_plan_shortfalls(plan: SeasonPlan, as_of: str | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the shortfalls that can still be helped, and those whose tournaments have all been played."""

    rows = [dict(row) for row in plan.unresolved_participation_shortfalls or []]
    split = christmas_split_date(plan.start_date, plan.end_date) if plan.start_date and plan.end_date else None
    tournaments = [
        {"date": t.date.isoformat() if t.date else "", "age_group": t.age_group, "cancelled": t.cancelled}
        for t in plan.tournaments
    ]
    return split_played(with_last_tournament_date(rows, tournaments, split), as_of)


def participation_shortfall_status(
    rows: list[dict[str, Any]], played: Sequence[Mapping[str, Any]] = ()
) -> tuple[bool, str]:
    """Return whether nothing remains to be done, and the headline."""

    shortages = club_shortages(rows)
    unsettled = open_shortages(shortages)
    sentences = [_open_summary(rows, unsettled) if unsettled else "Oppfylt"]
    counts = count_by_avoidability(shortages)
    if count := counts.get(PROVEN_INFEASIBLE):
        sentences.append(f"{count} {_shortage_word(count)} kan ikke dekkes med de turneringene som finnes")
    if count := counts.get(OPERATOR_ACCEPTED):
        sentences.append(f"{count} {_shortage_word(count)} er godkjent av operatør")
    if count := len(club_shortages(played)):
        sentences.append(f"{count} {_shortage_word(count)} gjelder en periode der alle turneringene er spilt")
    return not unsettled, ". ".join(sentences)


def _open_summary(rows: list[dict[str, Any]], unsettled: list[Mapping[str, Any]]) -> str:
    keys = {(s["club"], s["age_group"], s["scope"]) for s in unsettled}
    teams = [
        row
        for shortage, row in ((club_shortages([row]), row) for row in rows)
        if shortage and (shortage[0]["club"], shortage[0]["age_group"], shortage[0]["scope"]) in keys
    ]
    if len(teams) <= LISTED_SHORTFALL_LIMIT:
        return f"{len(teams)} avvik: " + ", ".join(_team_label(row) for row in teams)

    ordered = sorted(unsettled, key=lambda s: (-s["missing"], s["club"], s["age_group"], s["scope"]))
    listed = ", ".join(
        f"{s['club']} {s['age_group']}{_SCOPE_LABELS.get(s['scope'], '')} (mangler {s['missing']})"
        for s in ordered[:LISTED_SHORTFALL_LIMIT]
    )
    more = f" og {len(ordered) - LISTED_SHORTFALL_LIMIT} flere" if len(ordered) > LISTED_SHORTFALL_LIMIT else ""
    avoidable = count_by_avoidability(unsettled).get(AVOIDABLE, 0)
    return (
        f"{len(unsettled)} {_shortage_word(len(unsettled))} fordelt på klubb, aldersgruppe og periode "
        f"({avoidable} kan unngås, {len(unsettled) - avoidable} er ikke avklart): "
        f"{listed}{more}. Detaljer per lag vises under"
    )


def _team_label(row: dict[str, Any]) -> str:
    half = row.get("half") or row.get("period")
    suffix = f",{_SCOPE_LABELS.get(half, f' {half}')}" if half else ""
    return f"{row.get('label', '?')} ({row.get('actual', '?')}/{row.get('target', '?')}{suffix})"


def _shortage_word(count: int) -> str:
    return "mangel" if count == 1 else "mangler"
