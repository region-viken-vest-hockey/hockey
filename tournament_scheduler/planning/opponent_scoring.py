"""How varied the opponents are, for each team and for each club."""

from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from tournament_scheduler.planning.candidate_identity import TeamIdentity, _team_identity
from tournament_scheduler.shape.guest_slots import is_guest_team as _is_guest_team

Pair = Tuple[TeamIdentity, TeamIdentity]


def opponent_diversity(tournaments: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    pair_counts: Dict[Tuple[TeamIdentity, TeamIdentity], int] = {}
    same_club_pairs: set[Tuple[TeamIdentity, TeamIdentity]] = set()
    inter_club_pairs: set[Tuple[TeamIdentity, TeamIdentity]] = set()
    novel_games = 0
    total_games = 0
    # The universe of *possible* inter-club opponents is every cross-club
    # pair drawn from all teams that appear anywhere in the season for an
    # age group — not just pairs that happened to share a tournament, which
    # would make `inter_club_diversity` trivially ~100% (round-robin means
    # co-attendance already implies they played).
    teams_by_age_group: Dict[Optional[str], set[TeamIdentity]] = {}

    for t in tournaments:
        teams = [team for team in t.get("teams", []) if not _is_guest_team(team)]
        age_group = t.get("age_group")
        teams_by_age_group.setdefault(age_group, set()).update(_team_identity(tm) for tm in teams)

        identity_by_label = {team.get("label"): _team_identity(team) for team in teams}
        for game in t.get("games", []):
            home_label, away_label = game.get("home"), game.get("away")
            home_identity = identity_by_label.get(home_label)
            away_identity = identity_by_label.get(away_label)
            if home_identity is None or away_identity is None:
                continue
            pair = (away_identity, home_identity) if away_identity < home_identity else (home_identity, away_identity)
            total_games += 1
            if pair not in pair_counts:
                novel_games += 1
            pair_counts[pair] = pair_counts.get(pair, 0) + 1

            if home_identity[0] == away_identity[0]:
                same_club_pairs.add(pair)
            else:
                inter_club_pairs.add(pair)

    unique_pairs = len(pair_counts)
    pairwise_novelty = (novel_games / total_games) if total_games else 0.0
    repeat_distribution: Dict[int, int] = {}
    for count in pair_counts.values():
        repeat_distribution[count] = repeat_distribution.get(count, 0) + 1
    pairs_meeting_3_plus = sum(v for k, v in repeat_distribution.items() if k >= 3)
    max_pair_repeat = max(pair_counts.values()) if pair_counts else 0

    inter_club_universe: set[Tuple[TeamIdentity, TeamIdentity]] = set()
    for identities in teams_by_age_group.values():
        for a, b in combinations(sorted(identities), 2):
            if a[0] != b[0]:
                inter_club_universe.add((a, b))
    inter_club_diversity = (len(inter_club_pairs) / len(inter_club_universe)) if inter_club_universe else 0.0
    return {
        "unique_pairs": unique_pairs,
        "pairwise_novelty": pairwise_novelty,
        "pair_repeat_distribution": repeat_distribution,
        "pairs_meeting_3_plus": pairs_meeting_3_plus,
        "max_pair_repeat": max_pair_repeat,
        **_club_diversity(pair_counts, teams_by_age_group),
        "inter_club_diversity": inter_club_diversity,
        "same_club_pairing_count": len(same_club_pairs),
        **_same_club_clustering(tournaments),
    }


def _club_diversity(
    pair_counts: Mapping[Pair, int], teams_by_age_group: Mapping[Optional[str], "set[TeamIdentity]"],
) -> Dict[str, Any]:
    # Club-level opponent identity (see participation.opponent_diversity): repeat claims and
    # diversity are aggregated to (club, age_group) pairs, so a change in which
    # sibling squad an opponent meets does not read as a new opponent. Squad
    # supply is the opportunity baseline, so a large club that supplies more
    # squads is not penalized merely for being available.
    squads_by_club_age: Dict[Tuple[str, Optional[str]], set] = {}
    for age_group, identities in teams_by_age_group.items():
        for identity in identities:
            squads_by_club_age.setdefault((identity[0], age_group), set()).add(identity)

    club_pair_counts: Dict[Tuple[Tuple[str, Optional[str]], Tuple[str, Optional[str]]], int] = {}
    opposing_club_games: Dict[TeamIdentity, Dict[str, int]] = {}
    for (a, b), count in pair_counts.items():
        if a[0] == b[0]:
            continue
        club_a, club_b = sorted(((a[0], a[2]), (b[0], b[2])))
        club_pair_counts[(club_a, club_b)] = club_pair_counts.get((club_a, club_b), 0) + count
        games_a = opposing_club_games.setdefault(a, {})
        games_a[b[0]] = games_a.get(b[0], 0) + count
        games_b = opposing_club_games.setdefault(b, {})
        games_b[a[0]] = games_b.get(a[0], 0) + count
    club_pair_repeat_distribution: Dict[int, int] = {}
    for count in club_pair_counts.values():
        club_pair_repeat_distribution[count] = club_pair_repeat_distribution.get(count, 0) + 1
    club_pairs_meeting_3_plus = sum(
        v for k, v in club_pair_repeat_distribution.items() if k >= 3
    )
    max_club_pair_repeat = max(club_pair_counts.values()) if club_pair_counts else 0

    min_distinct_opponent_clubs = 0
    max_club_exposure_index = 0.0
    if opposing_club_games:
        min_distinct_opponent_clubs = min(
            len(clubs) for clubs in opposing_club_games.values()
        )
        for identity, club_games in opposing_club_games.items():
            total_games_for_team = sum(club_games.values())
            age_group = identity[2]
            total_squads = len(teams_by_age_group.get(age_group, set()))
            if total_games_for_team <= 0 or total_squads <= 0:
                continue
            for club, games in club_games.items():
                expected_share = len(squads_by_club_age.get((club, age_group), set())) / total_squads
                share = games / total_games_for_team
                index = (share / expected_share) if expected_share else 0.0
                max_club_exposure_index = max(max_club_exposure_index, index)
    return {
        "club_pair_repeat_distribution": club_pair_repeat_distribution,
        "club_pairs_meeting_3_plus": club_pairs_meeting_3_plus,
        "max_club_pair_repeat": max_club_pair_repeat,
        "min_distinct_opponent_clubs": min_distinct_opponent_clubs,
        "max_club_exposure_index": round(max_club_exposure_index, 6),
    }


def _same_club_clustering(tournaments: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    # `max_same_club_per_tournament` alone can't distinguish a
    # single unavoidable 3-team tournament from a candidate that clusters
    # 3+ teams from one club repeatedly, so baseline/local-search/CP-SAT
    # candidates are also compared on these two explicit metrics.
    max_same_club_per_tournament = 0
    club_count_excess_over_2 = 0
    tournaments_with_3plus_same_club = 0
    for t in tournaments:
        club_counts: Dict[str, int] = {}
        for team in t.get("teams", []):
            if _is_guest_team(team):
                continue
            club = team.get("club")
            if club:
                club_counts[club] = club_counts.get(club, 0) + 1
        if club_counts:
            max_same_club_per_tournament = max(max_same_club_per_tournament, max(club_counts.values()))
            club_count_excess_over_2 += sum(max(0, count - 2) for count in club_counts.values())
            if max(club_counts.values()) >= 3:
                tournaments_with_3plus_same_club += 1
    return {
        "max_same_club_teams_per_tournament": max_same_club_per_tournament,
        "club_count_excess_over_2": club_count_excess_over_2,
        "tournaments_with_3plus_same_club": tournaments_with_3plus_same_club,
    }
