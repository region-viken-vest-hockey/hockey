"""What the canonical batch dry-run says about proposed extra tournaments.

The solver does not know every rule. When the dry-run refuses the proposal, this module names the
choices behind the refusal, so that the search can leave them out and try again. Two things are no
refusal, because only a person can settle them: a host that must confirm its ice, and shorter rest
that the caller asked for. The report lists both.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from tournament_scheduler.participation.targets import TeamIdentity
from tournament_scheduler.participation.team_schedule_quality import CLOSE_GAP_DAYS, PREFERRED_GAP_DAYS
from tournament_scheduler.placement.extra_tournaments_cpsat import ExtraTournament

#: The regression that a team gets when its rest is shorter than this many days.
_REST_CODES = {"more_gaps_under_7_days": CLOSE_GAP_DAYS, "more_gaps_under_14_days": PREFERRED_GAP_DAYS}

#: Age group, host, day and team: one team that must not be in that extra tournament.
RuledOut = tuple[str, str, date, TeamIdentity]


@dataclass(frozen=True)
class Review:
    #: Every rule passes, apart from what a person must confirm or accept.
    accepted: bool
    ruled_out: frozenset[RuledOut]
    report: dict[str, Any]


def review_proposal(
    tournaments: Sequence[ExtraTournament], operations: Sequence[Mapping[str, Any]],
    dry_run: Mapping[str, Any] | None, *, rest_days: int,
) -> Review:
    """Judge the proposal by the dry-run report. An empty proposal has nothing to refuse."""

    if dry_run is None:
        return Review(True, frozenset(), {"applicable": False, "blockers": [], "host_confirmations": [],
                                          "shorter_rest": []})
    checks = dry_run["verdict"]["checks"]
    settled_elsewhere = ("operational_acceptable", "consequences_acceptable")
    accepted = all(ok for name, ok in checks.items() if name not in settled_elsewhere)
    asked_for = {code for code, days in _REST_CODES.items() if rest_days < days}
    worse = dry_run["regression_acceptance"].get("unaccepted_regressions") or []
    refused = [row for row in worse if row["code"] not in asked_for]
    needed = dry_run["operational_acceptability"].get("required_placement_exceptions") or []
    waiting = {op["tournament_id"] for op, item in zip(operations, tournaments, strict=True) if not item.site.confirmed}
    exceptions = {str(item["tournament_id"]): item["exception"] for item in needed}
    # Work that an operator can settle is expected only where the ice was not confirmed.
    unexpected = not checks["operational_acceptable"] and not (
        exceptions and set(exceptions) <= waiting)
    accepted = accepted and not unexpected and not refused
    return Review(
        accepted,
        frozenset() if accepted else _choices(tournaments, operations, dry_run, refused),
        {
            "applicable": bool(dry_run["verdict"]["applicable"]) and not waiting,
            "blockers": [] if accepted else list(dry_run["verdict"]["blockers"]),
            # The exception is what the batch asks for. It is empty when only the search knows that the
            # calendar cannot show free ice that day.
            "host_confirmations": [
                {"tournament_id": tournament_id, "placement_exception": exceptions.get(tournament_id)}
                for tournament_id in sorted(waiting)],
            "shorter_rest": [
                {"club": row["club"], "team": row["team"], "age_group": row["age_group"], "code": row["code"]}
                for row in worse if row["code"] in asked_for],
        },
    )


def _choices(
    tournaments: Sequence[ExtraTournament], operations: Sequence[Mapping[str, Any]],
    dry_run: Mapping[str, Any], refused: Sequence[Mapping[str, Any]],
) -> frozenset[RuledOut]:
    """The team choices behind the refusal; every team of a tournament that is itself refused."""

    refused_teams = {(str(row["club"]), str(row["team"]), str(row["age_group"])) for row in refused}
    text = " ".join(dry_run["verdict"]["blockers"])
    text += " ".join(str(v) for v in dry_run["verification_result"].get("violations") or [])
    found = set()
    for item, operation in zip(tournaments, operations, strict=True):
        named = operation["tournament_id"] in text
        found |= {(item.site.age_group, item.site.host_club, item.site.day, team)
                  for team in item.teams if named or team in refused_teams}
    return frozenset(found)


__all__ = ["Review", "RuledOut", "review_proposal"]
