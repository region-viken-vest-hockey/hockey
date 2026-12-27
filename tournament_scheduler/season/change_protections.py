"""Durable intent guards for accepted promoted-season changes.

A hard-valid later repair can still accidentally undo an earlier club request.
Change protections preserve the exact participant-placement intent of accepted
manual maintenance until an operator explicitly releases/supersedes it.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.participation.withdrawals import (
    WITHDRAWN_INELIGIBLE_FIELD,
    active_withdrawals,
    project_into_problem,
    team_identity,
    withdrawn_ineligible_entries,
    withdrawn_team_identities_for_tournament,
)
from tournament_scheduler.season.state import CHANGE_PROTECTIONS_KEY
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256

ACTIVE = "active"
RELEASED = "released"
MUST_PARTICIPATE = "must_participate"
MUST_NOT_PARTICIPATE = "must_not_participate"
PLACEMENT_FIELD = "placement_field"


def _protection_id(
    *,
    kind: str,
    team: Mapping[str, Any],
    tournament_id: str,
    request_id: str,
    source_revision: str,
) -> str:
    digest = stable_payload_sha256(
        {
            "kind": kind,
            "team": dict(zip(("club", "label", "age_group"), team_identity(team), strict=True)),
            "tournament_id": tournament_id,
            "request_id": request_id,
            "source_revision": source_revision,
        }
    )
    return f"change:{digest[:16]}"


def build_swap_protections(
    *,
    team_a: Mapping[str, Any],
    tournament_a_id: str,
    team_b: Mapping[str, Any],
    tournament_b_id: str,
    request_id: str,
    actor: str,
    note: str,
    created_at: str,
    source_revision: str,
) -> list[dict[str, Any]]:
    """Protect both sides of an accepted A<->B roster swap."""

    records: list[dict[str, Any]] = []
    for team, old_tournament, new_tournament in (
        (team_a, tournament_a_id, tournament_b_id),
        (team_b, tournament_b_id, tournament_a_id),
    ):
        for kind, tournament_id in (
            (MUST_PARTICIPATE, new_tournament),
            (MUST_NOT_PARTICIPATE, old_tournament),
        ):
            record = {
                "kind": kind,
                "status": ACTIVE,
                "team": dict(zip(("club", "label", "age_group"), team_identity(team), strict=True)),
                "tournament_id": tournament_id,
                "request_id": request_id,
                "created_at": created_at,
                "created_by": actor,
                "note": note or "",
                "source_event": "participant_swap",
            }
            record["id"] = _protection_id(
                kind=kind,
                team=record["team"],
                tournament_id=tournament_id,
                request_id=request_id,
                source_revision=source_revision,
            )
            records.append(record)
    return records


def build_net_roster_protections(
    *,
    before_plan: Mapping[str, Any],
    after_plan: Mapping[str, Any],
    tournament_ids: list[str] | set[str],
    request_id: str,
    actor: str,
    note: str,
    created_at: str,
    source_revision: str,
    source_event: str = "participant_swap",
) -> list[dict[str, Any]]:
    """Protect the net roster change of the given tournaments.

    Derived from the original -> final membership per (tournament, full team
    identity), so chained operations protect only their result: a transient
    assignment (three-team rotation) or a change that is undone within the
    same operation set (swap and swap back) creates no protection.
    """

    def rosters(plan: Mapping[str, Any]) -> dict[str, dict[tuple[str, str, str], dict[str, str]]]:
        result: dict[str, dict[tuple[str, str, str], dict[str, str]]] = {}
        for tournament in plan.get("tournaments", []) or []:
            tournament_id = str(tournament.get("id") or "")
            if tournament_id not in wanted:
                continue
            age_group = str(tournament.get("age_group") or "")
            members: dict[tuple[str, str, str], dict[str, str]] = {}
            for team in tournament.get("teams", []) or []:
                if bool(team.get("guest", False)):
                    continue
                identity = team_identity(team, age_group)
                members[identity] = {
                    "club": identity[0],
                    "label": identity[1],
                    "age_group": identity[2],
                }
            result[tournament_id] = members
        return result

    wanted = {str(item) for item in tournament_ids}
    before = rosters(before_plan)
    after = rosters(after_plan)
    records: list[dict[str, Any]] = []
    for tournament_id in sorted(wanted):
        before_members = before.get(tournament_id, {})
        after_members = after.get(tournament_id, {})
        changes = [
            (MUST_PARTICIPATE, after_members[identity])
            for identity in sorted(set(after_members) - set(before_members))
        ] + [
            (MUST_NOT_PARTICIPATE, before_members[identity])
            for identity in sorted(set(before_members) - set(after_members))
        ]
        for kind, team in changes:
            record = {
                "kind": kind,
                "status": ACTIVE,
                "team": dict(team),
                "tournament_id": tournament_id,
                "request_id": request_id,
                "created_at": created_at,
                "created_by": actor,
                "note": note or "",
                "source_event": source_event,
            }
            record["id"] = _protection_id(
                kind=kind,
                team=record["team"],
                tournament_id=tournament_id,
                request_id=request_id,
                source_revision=source_revision,
            )
            records.append(record)
    return records


def build_participant_replacement_protections(
    *,
    removed_team: Mapping[str, Any],
    added_team: Mapping[str, Any],
    tournament_id: str,
    request_id: str,
    actor: str,
    note: str,
    created_at: str,
    source_revision: str,
) -> list[dict[str, Any]]:
    """Protect an accepted one-tournament participant substitution."""

    records: list[dict[str, Any]] = []
    for team, kind in (
        (added_team, MUST_PARTICIPATE),
        (removed_team, MUST_NOT_PARTICIPATE),
    ):
        record = {
            "kind": kind,
            "status": ACTIVE,
            "team": dict(zip(("club", "label", "age_group"), team_identity(team), strict=True)),
            "tournament_id": tournament_id,
            "request_id": request_id,
            "created_at": created_at,
            "created_by": actor,
            "note": note or "",
            "source_event": "participant_replacement",
        }
        record["id"] = _protection_id(
            kind=kind,
            team=record["team"],
            tournament_id=tournament_id,
            request_id=request_id,
            source_revision=source_revision,
        )
        records.append(record)
    return records


def build_move_protections(
    *,
    tournament_id: str,
    changed_fields: Mapping[str, Any],
    request_id: str,
    actor: str,
    note: str,
    created_at: str,
    source_revision: str,
) -> list[dict[str, Any]]:
    """Protect only the placement fields an accepted move intentionally changed."""

    records: list[dict[str, Any]] = []
    for field in ("date", "arena", "host_club", "start_time"):
        if field not in changed_fields:
            continue
        value = changed_fields[field]
        synthetic_team = {
            "club": "",
            "label": f"{tournament_id}:{field}",
            "age_group": "",
        }
        record = {
            "kind": PLACEMENT_FIELD,
            "status": ACTIVE,
            "team": synthetic_team,
            "tournament_id": tournament_id,
            "field": field,
            "value": value,
            "request_id": request_id,
            "created_at": created_at,
            "created_by": actor,
            "note": note or "",
            "source_event": "move",
        }
        record["id"] = _protection_id(
            kind=f"{PLACEMENT_FIELD}:{field}:{value}",
            team=synthetic_team,
            tournament_id=tournament_id,
            request_id=request_id,
            source_revision=source_revision,
        )
        records.append(record)
    return records


def active_change_protections(decisions: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(record)
        for record in decisions.get(CHANGE_PROTECTIONS_KEY, []) or []
        if isinstance(record, Mapping) and str(record.get("status") or ACTIVE) == ACTIVE
    ]


def protection_violations(
    plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
    new_withdrawals: Iterable[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Return violations of active change protections.

    They rest while their tournament is cancelled, or while their team is withdrawn or absent.
    """

    tournaments = {
        str(tournament.get("id") or ""): tournament
        for tournament in plan.get("tournaments", []) or []
        if tournament.get("id")
    }
    # A planning problem carries the withdrawals in projected form, canonical decisions as records.
    away = project_into_problem(
        {WITHDRAWN_INELIGIBLE_FIELD: withdrawn_ineligible_entries(decisions)},
        records=[*active_withdrawals(decisions), *new_withdrawals],
    )
    violations: list[dict[str, Any]] = []
    for protection in active_change_protections(decisions):
        tournament_id = str(protection.get("tournament_id") or "")
        team = protection.get("team") or {}
        identity = team_identity(team)
        tournament = tournaments.get(tournament_id)
        if tournament is not None and tournament.get("cancelled"):
            continue
        present = bool(
            tournament
            and any(
                team_identity(candidate, str(tournament.get("age_group") or "")) == identity
                for candidate in tournament.get("teams", []) or []
                if not bool(candidate.get("guest", False))
            )
        )
        kind = str(protection.get("kind") or "")
        if kind == PLACEMENT_FIELD:
            field = str(protection.get("field") or "")
            expected = protection.get("value")
            actual = tournament.get(field) if tournament is not None else None
            violated = tournament is None or actual != expected
        else:
            field = ""
            expected = None
            actual = None
            violated = kind == (MUST_NOT_PARTICIPATE if present else MUST_PARTICIPATE)
            if violated and tournament is not None and not present:
                violated = identity not in withdrawn_team_identities_for_tournament(
                    away, tournament_id, identity[2], tournament.get("date")
                )
        if violated:
            violations.append(
                {
                    "code": "change_protection_violation",
                    "protection_id": protection.get("id"),
                    "request_id": protection.get("request_id") or "",
                    "kind": kind,
                    "team": dict(team),
                    "tournament_id": tournament_id,
                    "field": field or None,
                    "expected": expected,
                    "actual": actual,
                    "message": (
                        f"Accepted change protection {protection.get('id')} "
                        f"({kind}) would be undone in {tournament_id}"
                    ),
                }
            )
    return violations


def append_change_protections(
    decisions: dict[str, Any],
    protections: list[dict[str, Any]],
) -> None:
    records = decisions[CHANGE_PROTECTIONS_KEY] = list(decisions.get(CHANGE_PROTECTIONS_KEY) or [])
    existing_ids = {
        str(record.get("id") or "")
        for record in records
        if isinstance(record, Mapping)
    }
    for protection in protections:
        protection_id = str(protection.get("id") or "")
        if protection_id and protection_id not in existing_ids:
            records.append(dict(protection))
            existing_ids.add(protection_id)


__all__ = [
    "ACTIVE",
    "MUST_NOT_PARTICIPATE",
    "MUST_PARTICIPATE",
    "PLACEMENT_FIELD",
    "RELEASED",
    "active_change_protections",
    "append_change_protections",
    "build_move_protections",
    "build_net_roster_protections",
    "build_participant_replacement_protections",
    "build_swap_protections",
    "protection_violations",
    "team_identity",
]
