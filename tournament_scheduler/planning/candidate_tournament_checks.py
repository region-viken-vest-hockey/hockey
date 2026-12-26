"""Check one tournament against the planning problem: date, field, ice time, host and roster."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Mapping, Optional

from tournament_scheduler.hosting.representation import (
    host_eligible_teams as _host_eligible_teams,
    host_represented_in as _host_represented_in,
)
from tournament_scheduler.participation.withdrawals import (
    withdrawn_team_count_for_tournament as _withdrawn_team_count_for_tournament,
    withdrawn_team_identities_for_tournament as _withdrawn_team_identities_for_tournament,
)
from tournament_scheduler.planning.candidate_facts import SeasonFacts
from tournament_scheduler.planning.candidate_findings import Findings
from tournament_scheduler.planning.candidate_identity import _display_label, _team_identity
from tournament_scheduler.shape.effective_shape import compute_effective_tournament_shape, shape_violation
from tournament_scheduler.shape.guest_slots import (
    capacity_places as _capacity_places,
    is_guest_team as _is_guest_team,
    rvv_teams as _rvv_teams,
)
from tournament_scheduler.shape.occupancy import governing_minimum_ice_time_minutes, minimum_playing_requirement_minutes


def check_tournament(
    t: Mapping[str, Any],
    t_date: date,
    rest_rounds: int,
    duplicate_labels: "set[str]",
    facts: SeasonFacts,
    findings: Findings,
) -> Optional[Dict[str, Any]]:
    """Run every check, and return the shape when the registered pool forced a smaller field."""
    t_id = t.get("id", "?")
    _check_date_and_host_policy(t, t_id, t_date, facts, findings)
    _check_withdrawn_teams(t, t_id, facts, findings)
    constrained_shape = _check_shape(t, t_id, rest_rounds, facts, findings)
    _check_ice_time(t, t_id, facts, findings)
    _check_host_plays(t, t_id, facts, findings)
    _check_capacity(t, t_id, facts, findings)
    _check_registered(t, t_id, duplicate_labels, facts, findings)
    return constrained_shape


def _check_date_and_host_policy(
    t: Mapping[str, Any], t_id: str, t_date: date, facts: SeasonFacts, findings: Findings,
) -> None:
    start, end = facts.window_start, facts.window_end
    if start and end and not (start <= t_date <= end):
        findings.violate(
            "date_outside_window",
            f"Tournament {t_id} on {t_date.isoformat()} is outside the planning "
            f"window {start.isoformat()}..{end.isoformat()}",
            t_id,
        )

    if t_date in facts.excluded_dates:
        findings.violate(
            "holiday_date_used",
            f"Tournament {t_id} is scheduled on excluded holiday date "
            f"{t_date.isoformat()} ({facts.excluded_dates[t_date]})",
            t_id,
            date=t_date.isoformat(),
            reason=facts.excluded_dates[t_date],
        )

    if t_date in facts.banned_dates:
        findings.violate("banned_date_used", f"Tournament {t_id} is scheduled on banned date {t_date.isoformat()}", t_id)

    host_club = t.get("host_club")
    if host_club and host_club in facts.excluded_host_clubs:
        findings.violate(
            "excluded_host_club_used",
            f"Tournament {t_id} is hosted by excluded club {host_club!r}",
            t_id,
        )


def _check_withdrawn_teams(t: Mapping[str, Any], t_id: str, facts: SeasonFacts, findings: Findings) -> None:
    shape_age_group = str(t.get("age_group") or "")
    # A durable participation withdrawal makes the team ineligible for the
    # age group until it is explicitly released. This is verified
    # independently of the shape rule so a roster that silently regains the
    # team (a later maintenance, rebuild or newly materialized tournament)
    # is refused rather than quietly restoring eligibility.
    withdrawn_identities = _withdrawn_team_identities_for_tournament(
        facts.problem, str(t_id), shape_age_group, t.get("date")
    )
    if withdrawn_identities:
        for team in t.get("teams", []) or []:
            team_age_group = str(team.get("age_group") or shape_age_group)
            identity = (
                str(team.get("club") or ""),
                str(team.get("label") or ""),
                team_age_group,
            )
            if identity in withdrawn_identities:
                findings.violate(
                    "withdrawn_team_participating",
                    f"Team {identity[1]!r} has withdrawn from {shape_age_group or 'the age group'} "
                    f"and may not participate in tournament {t_id} until the withdrawal is "
                    "explicitly released",
                    t_id,
                    club=identity[0],
                    label=identity[1],
                    age_group=team_age_group,
                )


def _check_shape(
    t: Mapping[str, Any], t_id: str, rest_rounds: int, facts: SeasonFacts, findings: Findings,
) -> Optional[Dict[str, Any]]:
    """Compare the field with the shape that the complete registered pool supports.

    A rest or a small field that the pool could avoid is a hard violation. When the whole pool is
    too small, the shape is returned as evidence instead.
    """
    shape_age_group = str(t.get("age_group") or "")
    # A recorded participation withdrawal reduces the *eligible* shape pool
    # for the tournaments it scopes, without rewriting the registered
    # roster (historical participations stay legal). This
    # is what makes a genuine season/age-group withdrawal legal while a
    # one-tournament absence without a record still fails closed.
    shape_registered_count = max(
        0,
        facts.registered_count.get(shape_age_group, 0)
        - _withdrawn_team_count_for_tournament(
            facts.problem, str(t_id), shape_age_group, t.get("date")
        ),
    )
    shape = compute_effective_tournament_shape(
        shape_age_group,
        shape_registered_count,
        configured_rounds=facts.of("rounds_per_tournament").get(shape_age_group),
        parallel_game_capacity=facts.of("parallel_games").get(shape_age_group),
    )
    actual_team_count = _capacity_places(t)
    if shape_violation(shape, actual_team_count, rest_rounds):
        requirement = (
            f"{shape.effective_team_count} teams"
            if not shape.input_constrained
            else f"{shape.effective_team_count} teams (input-constrained, {shape.registered_team_count} registered)"
        )
        findings.violate(
            "bye_team_not_allowed",
            f"Tournament {t_id} ({shape_age_group}) has {actual_team_count} teams; "
            f"the registered pool supports {requirement} with at most "
            f"{shape.unavoidable_bye_count} unavoidable rest round(s)",
            t_id,
        )
    elif shape.input_constrained and actual_team_count == shape.effective_team_count:
        return {"tournament_id": t_id, **shape.as_dict()}
    return None


def _check_ice_time(t: Mapping[str, Any], t_id: str, facts: SeasonFacts, findings: Findings) -> None:
    shape_age_group = str(t.get("age_group") or "")
    actual_round_count = max((int(game.get("round_number") or 0) for game in t.get("games") or []), default=0)
    configured_ice_time = facts.of("ice_time_minutes").get(shape_age_group)
    # A host-confirmed per-tournament override is the effective booked
    # window; the actual-playing-requirement floor must be checked against
    # it so an override can never make a tournament physically impossible.
    override_ice_time = facts.ice_time_overrides.get(t_id)
    effective_ice_time = configured_ice_time
    if isinstance(override_ice_time, int) and override_ice_time > 0:
        effective_ice_time = override_ice_time
    configured_round_length = facts.of("round_length_minutes").get(shape_age_group)
    # The governing booking floor stays a hard planning constraint on the
    # effective occupancy. The reconciliation/audit boundary (never this
    # verifier) reclassifies a source-confirmed accepted interval below the
    # floor as a durable feasibility finding using canonical evidence and
    # an exact interval match.
    if isinstance(effective_ice_time, int) and effective_ice_time > 0:
        governing_floor = governing_minimum_ice_time_minutes(shape_age_group)
        if governing_floor is not None and effective_ice_time < governing_floor:
            findings.violate(
                "ice_time_governing_minimum",
                f"Tournament {t_id} ({shape_age_group}) has ice_time_minutes={effective_ice_time}, "
                f"below the governing minimum booking window of {governing_floor} minutes",
                t_id,
                age_group=shape_age_group,
                configured_ice_time_minutes=effective_ice_time,
                minimum_required_minutes=governing_floor,
            )
    if isinstance(effective_ice_time, int) and effective_ice_time > 0:
        minimum_playing = minimum_playing_requirement_minutes(configured_round_length, actual_round_count)
        if minimum_playing > 0 and effective_ice_time < minimum_playing:
            findings.violate(
                "ice_time_playing_minimum",
                f"Tournament {t_id} ({shape_age_group}) has ice_time_minutes={effective_ice_time}, "
                f"below the minimum {minimum_playing} minutes required for {actual_round_count} "
                f"rounds of {configured_round_length} minutes plus changeovers",
                t_id,
                age_group=shape_age_group,
                configured_ice_time_minutes=effective_ice_time,
                minimum_required_minutes=minimum_playing,
                round_count=actual_round_count,
                round_length_minutes=configured_round_length,
            )


def _check_host_plays(t: Mapping[str, Any], t_id: str, facts: SeasonFacts, findings: Findings) -> None:
    host_club = t.get("host_club")
    age_group: Any = t.get("age_group")
    # This check is already scoped to the tournament's OWN
    # participant list (`t.get("teams", [])`), not the roster-wide set
    # -- `_host_eligible_teams` only asks whether the invariant applies
    # at all (does the host club have *some* eligible team registered
    # for this age group anywhere), while `_host_represented_in` checks
    # this specific tournament's actual participants. It therefore
    # already independently catches any regression in host/participant
    # derivation upstream (baseline planner, Stage 3 optimizer, CP-SAT)
    # without needing a second, separate check for the same invariant.
    if host_club and _host_eligible_teams(facts.problem.get("teams", []), host_club, age_group) and not _host_represented_in(_rvv_teams(t), host_club):
        findings.violate("host_team_missing", f"Tournament {t_id} host {host_club!r} has an eligible team in {age_group} but none participates", t_id)


def _check_capacity(t: Mapping[str, Any], t_id: str, facts: SeasonFacts, findings: Findings) -> None:
    age_group: Any = t.get("age_group")
    max_teams = facts.of("parallel_games").get(age_group)
    team_count = _capacity_places(t)
    if isinstance(max_teams, int) and max_teams > 0 and team_count > max_teams * 2:
        findings.violate(
            "tournament_over_capacity",
            f"Tournament {t_id} has {team_count} teams, exceeding the configured "
            f"capacity for {age_group} ({max_teams * 2} for {max_teams} parallel games)",
            t_id,
        )


def _check_registered(
    t: Mapping[str, Any], t_id: str, duplicate_labels: "set[str]", facts: SeasonFacts, findings: Findings,
) -> None:
    for team in t.get("teams", []):
        identity = _team_identity(team)
        if _is_guest_team(team):
            # A guest is deliberately not a registered RVV season team, so
            # it must not be rejected as `unregistered_team`.
            continue
        if facts.registered_teams and identity not in facts.registered_teams:
            findings.violate(
                "unregistered_team",
                f"Team {_display_label(identity, duplicate_labels)!r} in tournament {t_id} is not in "
                f"the registered roster ({identity[0]}/{identity[2]})",
                t_id,
            )
