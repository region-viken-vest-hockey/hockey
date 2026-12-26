"""Pairing, club-supply and opponent-exposure counts over search slots."""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity

ClubKey = Tuple[str, str]  # (club, age_group)
ExposureKey = Tuple[TeamIdentity, str]  # (subject squad, opposing club)


def count_squad_pairs(slots: List[SearchSlot]) -> Dict[Tuple[TeamIdentity, TeamIdentity], int]:
    counts: Dict[Tuple[TeamIdentity, TeamIdentity], int] = {}
    for slot in slots:
        ids = slot.team_ids
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pair = (ids[j], ids[i]) if ids[j] < ids[i] else (ids[i], ids[j])
                counts[pair] = counts.get(pair, 0) + 1
    return counts


def club_supply_by_age(
    slots: List[SearchSlot],
) -> Tuple[Dict[ClubKey, Set[TeamIdentity]], Dict[str, int]]:
    """Return each club's squads and the total squad count per age group."""

    squads_by_club_age: Dict[ClubKey, Set[TeamIdentity]] = {}
    for slot in slots:
        for identity in slot.team_ids:
            squads_by_club_age.setdefault((identity[0], slot.age_group), set()).add(identity)
    total_by_age: Dict[str, int] = {}
    for (_club, age_group), squads in squads_by_club_age.items():
        total_by_age[age_group] = total_by_age.get(age_group, 0) + len(squads)
    return squads_by_club_age, total_by_age


def subject_club_exposure(slots: List[SearchSlot]) -> Dict[ExposureKey, int]:
    """Count squad-pair co-attendance per *(subject squad, opposing club)*.

    The subject is the individual squad and the opponent identity is the
    opposing club within an age group (see
    :mod:`tournament_scheduler.participation.opponent_diversity`): a change in which
    sibling squad an opponent meets is not a new opponent, but concentrating
    one squad's own schedule on one club is visible. Keying on the subject
    (rather than an aggregate club pair) is what makes those two schedules
    distinguishable.
    """

    exposure: Dict[ExposureKey, int] = {}
    for slot in slots:
        for identity in slot.team_ids:
            own_club = identity[0]
            for other in slot.team_ids:
                if other[0] == own_club:
                    continue
                key = (identity, other[0])
                exposure[key] = exposure.get(key, 0) + 1
    return exposure


def count_club_pairs(slots: List[SearchSlot]) -> Dict[Tuple[ClubKey, ClubKey], int]:
    """Count co-attendance per *club* pair within an age group."""

    counts: Dict[Tuple[ClubKey, ClubKey], int] = {}
    for slot in slots:
        clubs = sorted({(identity[0], slot.age_group) for identity in slot.team_ids})
        for i in range(len(clubs)):
            for j in range(i + 1, len(clubs)):
                pair = (clubs[i], clubs[j])
                counts[pair] = counts.get(pair, 0) + 1
    return counts


def exposure_excess(
    count: int,
    subject_tournaments: int,
    club_squads: int,
    total_squads: int,
) -> float:
    """Exposure beyond the squad-supply expectation, or 0 when not excessive.

    The opportunity baseline is the subject's own tournament count multiplied
    by the opposing club's share of the age group's squads, so a large
    multi-squad club is expected to be met more often and a single subject
    concentrating on one club is penalized.
    """

    if subject_tournaments <= 0 or total_squads <= 0:
        return 0.0
    expected = subject_tournaments * club_squads / total_squads
    return count - expected if count > expected else 0.0
