"""The canonical registered-team pool and its registration-input diff.

The pool is the ``teams`` list frozen in the promoted verification-context
problem. Replacement, candidate discovery, participation fairness and the
hosting/home-representation views all read it; the controlled registration
input only seeds it. This module owns the pure rules for comparing the two and
for admitting one late registration; the revision-bound mutation lives in
``registered_team_add``.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.clubs.registry import CLUB_REGISTRY, canonicalize_club_name
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

TeamIdentity = tuple[str, str, str]  # (club, label, age_group)

DEFAULT_REGISTRATION_INPUT = "inputs/registrations/registered-teams.csv"


class RegisteredTeamPoolRefusal(SeasonStateError):
    """A typed, machine-readable refusal to change the registered pool."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"Refusing registered-team addition [{code}]: {message}")
        self.code = code


def team_ref(identity: TeamIdentity) -> dict[str, str]:
    return {"club": identity[0], "label": identity[1], "age_group": identity[2]}


def pool_identities(problem: Mapping[str, Any]) -> list[TeamIdentity]:
    return [
        (str(team.get("club") or ""), str(team.get("label") or ""), str(team.get("age_group") or ""))
        for team in problem.get("teams") or []
        if isinstance(team, Mapping)
    ]


def parse_effective_date(value: str | None) -> str:
    try:
        return date.fromisoformat(str(value or "").strip()).isoformat()
    except ValueError:
        raise RegisteredTeamPoolRefusal(
            "invalid_effective_date", f"effective date {value!r} is not an ISO date (YYYY-MM-DD)"
        ) from None


def registration_identities(csv_path: str | Path) -> tuple[list[TeamIdentity], str]:
    """Return the input's teams (canonical club names) and its validated source fingerprint."""

    from tournament_scheduler.pipeline.registered_teams import (
        RegisteredTeamsValidationError,
        build_registered_teams_payload,
    )

    try:
        payload, report = build_registered_teams_payload(csv_path)
    except RegisteredTeamsValidationError as exc:
        raise RegisteredTeamPoolRefusal(
            "invalid_registration_input", f"registration input {csv_path} is not valid: {exc}"
        ) from exc
    identities = [
        (canonicalize_club_name(str(club["club"])), str(label), str(group["age_group"]))
        for group in payload.get("age_groups") or []
        for club in group.get("clubs") or []
        for label in club.get("teams") or []
    ]
    return identities, str(report["source_sha256"])


def pending_registrations(problem: Mapping[str, Any], registered: list[TeamIdentity]) -> list[TeamIdentity]:
    """Registration-input teams that the canonical pool does not contain yet."""

    pool = set(pool_identities(problem))
    return sorted(identity for identity in registered if identity not in pool)


def admit_late_team(
    problem: Mapping[str, Any],
    registered: list[TeamIdentity],
    *,
    club: str,
    label: str,
    age_group: str,
) -> tuple[str, TeamIdentity]:
    """Return ``("add"|"noop", identity)`` or raise a distinct typed refusal."""

    label, age_group = label.strip(), age_group.strip()
    canonical_club = canonicalize_club_name(club)
    if age_group not in [str(group) for group in problem.get("age_groups") or []]:
        raise RegisteredTeamPoolRefusal("unknown_age_group", f"{age_group!r} is not an age group of this season")
    if canonical_club not in CLUB_REGISTRY:
        raise RegisteredTeamPoolRefusal("unknown_club", f"{club!r} is not in the club registry")
    if not label:
        raise RegisteredTeamPoolRefusal("missing_label", "a team label is required")
    identity = (canonical_club, label, age_group)
    if identity not in registered:
        raise RegisteredTeamPoolRefusal(
            "not_in_registration_input",
            f"{canonical_club}/{age_group}/{label} is not in the authoritative registration input",
        )
    pool = pool_identities(problem)
    if identity in pool:
        return "noop", identity
    if any(existing[1] == label and existing[2] == age_group for existing in pool):
        raise RegisteredTeamPoolRefusal(
            "duplicate_label",
            f"label {label!r} is already used by another {age_group} team; "
            "replacement and candidate lookup resolve teams by label",
        )
    return "add", identity
