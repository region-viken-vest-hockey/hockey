"""Incrementally maintained counters behind the search objective."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from tournament_scheduler.season.baseline_overlay import DEFAULT_CHANGE_COST_SCALE
from tournament_scheduler.stage3.search_counts import (
    ClubKey,
    ExposureKey,
    club_supply_by_age,
    count_club_pairs,
    count_squad_pairs,
    exposure_excess,
    subject_club_exposure,
)
from tournament_scheduler.stage3.search_objective import (
    DEFAULT_WEIGHTS,
    baseline_snapshots,
    resolve_change_weights,
    slot_change_category,
)
from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity


class ObjectiveCounters:
    """Counters behind the search objective, with one contribution per entry.

    Every ``_adjust_*``/``_move_*`` helper changes one entry and returns the
    resulting change in the objective, so a proposed move costs only what it
    touches. :class:`tournament_scheduler.stage3.search_state.SearchState`
    composes these into whole moves.
    """

    def __init__(
        self,
        slots: List[SearchSlot],
        weights_by_age_group: Dict[str, Dict[str, float]],
        *,
        baseline: Optional[Dict[str, Any]] = None,
        change_weights: Optional[Dict[str, float]] = None,
        change_scale: Optional[float] = None,
    ) -> None:
        self.slots = slots
        self.weights_by_age_group = weights_by_age_group
        self.baseline = baseline
        self.has_baseline = baseline is not None
        self.change_weights = resolve_change_weights(change_weights)
        self.change_scale = DEFAULT_CHANGE_COST_SCALE if change_scale is None else float(change_scale)
        self.age_group_by_team: Dict[TeamIdentity, str] = {
            identity: slot.age_group for slot in slots for identity in slot.team_ids
        }
        self.pair_counts: Dict[Tuple[TeamIdentity, TeamIdentity], int] = count_squad_pairs(slots)
        self.club_counts_by_slot: List[Dict[str, int]] = []
        for slot in slots:
            counts: Dict[str, int] = {}
            for identity in slot.team_ids:
                counts[identity[0]] = counts.get(identity[0], 0) + 1
            self.club_counts_by_slot.append(counts)
        self.dates_by_team: Dict[TeamIdentity, Counter] = {}
        for slot in slots:
            for identity in slot.team_ids:
                self.dates_by_team.setdefault(identity, Counter())[slot.date] += 1
        self.arena_date_index: Dict[Tuple[str, date], Set[int]] = {}
        for index, slot in enumerate(slots):
            if slot.arena:
                self.arena_date_index.setdefault((slot.arena, slot.date), set()).add(index)

        self.club_pair_counts: Dict[Tuple[ClubKey, ClubKey], int] = count_club_pairs(slots)
        self.squads_by_club_age, self.total_squads_by_age = club_supply_by_age(slots)
        self.exposure: Dict[ExposureKey, int] = subject_club_exposure(slots)
        # A subject's tournament count is invariant under team/date/host moves,
        # so the opportunity baseline only depends on the fixed squad supply.
        self.tournament_counts_by_subject: Dict[TeamIdentity, int] = {}
        for slot in slots:
            for identity in slot.team_ids:
                self.tournament_counts_by_subject[identity] = (
                    self.tournament_counts_by_subject.get(identity, 0) + 1
                )

        total = 0.0
        for pair, count in self.pair_counts.items():
            total += self._squad_pair_contribution(pair, count)
        for (subject, club), count in self.exposure.items():
            total += self._exposure_term(subject, club, count)
        for pair, count in self.club_pair_counts.items():
            total += self._club_pair_contribution(pair, count)
        for slot_index, counts in enumerate(self.club_counts_by_slot):
            age_group = slots[slot_index].age_group
            for count in counts.values():
                total += self._club_contribution(age_group, count)
        for team in self.dates_by_team:
            total += self._team_gap_contribution(team)
        self._baseline_snapshots = baseline_snapshots(baseline)
        self._slot_change_categories = [self._category_for(slot) for slot in slots]
        self.change_total = (
            sum(self.change_weights[cat] for cat in self._slot_change_categories)
            if self.has_baseline
            else 0.0
        )
        if self.has_baseline:
            total += self.change_scale * self.change_total
        self.total = total

    def _category_for(self, slot: SearchSlot) -> str:
        return slot_change_category(slot, self._baseline_snapshots.get(str(slot.tournament.get("id"))))

    def _refresh_slot_change(self, index: int) -> float:
        """Recompute one slot's change category; return its objective delta."""
        if not self.has_baseline:
            return 0.0
        new_category = self._category_for(self.slots[index])
        old_category = self._slot_change_categories[index]
        if new_category == old_category:
            return 0.0
        self._slot_change_categories[index] = new_category
        delta = self.change_weights[new_category] - self.change_weights[old_category]
        self.change_total += delta
        return self.change_scale * delta

    # -- metric-contribution helpers (pure functions of counts) ------------

    def _weights(self, age_group: str) -> Dict[str, float]:
        return self.weights_by_age_group.get(age_group, DEFAULT_WEIGHTS)

    def _squad_pair_contribution(self, pair: Tuple[TeamIdentity, TeamIdentity], count: int) -> float:
        """Same-club pairing cost for an exact squad pair.

        Opponent repetition is charged separately on
        :meth:`_exposure_term` (per subject squad) so a label-only change is
        not read as a repeated opponent.
        """
        if count <= 0:
            return 0.0
        a, b = pair
        if a[0] != b[0]:
            return 0.0
        weights = self._weights(self.age_group_by_team.get(a, ""))
        return weights["same_club_pairing"] * count

    def _club_pair_contribution(self, pair: Tuple[ClubKey, ClubKey], count: int) -> float:
        if count <= 1:
            return 0.0
        a, _b = pair
        return self._weights(a[1])["club_pair_repeat"] * (count - 1) ** 2

    def _exposure_term(self, subject: TeamIdentity, club: str, count: int) -> float:
        """Repetition cost for one (subject squad, opposing club) entry."""
        if count <= 0:
            return 0.0
        age_group = subject[2]
        weights = self._weights(age_group)
        club_squads = len(self.squads_by_club_age.get((club, age_group), set()))
        excess = exposure_excess(
            count,
            self.tournament_counts_by_subject.get(subject, 0),
            club_squads,
            self.total_squads_by_age.get(age_group, 0),
        )
        if excess <= 0:
            return 0.0
        return weights["pair_repeat"] * excess ** 2

    def _club_contribution(self, age_group: str, count: int) -> float:
        if count <= 1:
            return 0.0
        weights = self._weights(age_group)
        contribution = weights["same_club_cluster"] * (count - 1) ** 2
        contribution += weights["same_club_excess_over_2"] * max(0, count - 2)
        return contribution

    def _team_gap_contribution(self, team: TeamIdentity) -> float:
        counter = self.dates_by_team.get(team)
        if not counter:
            return 0.0
        ordered = sorted(counter.keys())
        if len(ordered) < 2:
            return 0.0
        weights = self._weights(self.age_group_by_team.get(team, ""))
        total = 0.0
        for prev, nxt in zip(ordered, ordered[1:]):
            gap = (nxt - prev).days
            if gap < 7:
                total += weights["gap_under_7"]
            elif gap < 14:
                total += weights["gap_under_14"]
        return total

    # -- atomic incremental updates -----------------------------------------
    #
    # Applying a sequence of these for one move and summing the deltas always
    # equals the full objective after minus before, in any order, because each
    # step reads the live state and never a cached snapshot.

    def _adjust_pair(self, pair: Tuple[TeamIdentity, TeamIdentity], delta_count: int) -> float:
        old_count = self.pair_counts.get(pair, 0)
        new_count = old_count + delta_count
        change = self._squad_pair_contribution(pair, new_count) - self._squad_pair_contribution(
            pair, old_count
        )
        if new_count <= 0:
            self.pair_counts.pop(pair, None)
        else:
            self.pair_counts[pair] = new_count
        a, b = pair
        if a[0] != b[0]:
            change += self._adjust_exposure(a, b[0], delta_count)
            change += self._adjust_exposure(b, a[0], delta_count)
        return change

    def _slot_club_pairs(self, slot_index: int) -> List[Tuple[ClubKey, ClubKey]]:
        """Distinct club pairs represented in one slot (at most once each)."""

        slot = self.slots[slot_index]
        clubs = sorted({(identity[0], slot.age_group) for identity in slot.team_ids})
        return [
            (clubs[i], clubs[j])
            for i in range(len(clubs))
            for j in range(i + 1, len(clubs))
        ]

    def _apply_club_pair_changes(
        self,
        before_pairs: List[Tuple[ClubKey, ClubKey]],
        after_pairs: List[Tuple[ClubKey, ClubKey]],
    ) -> float:
        """Apply the slot-level club-pair count delta, not the squad-pair count.

        A club pair is counted once per slot no matter how many sibling squads
        meet, so the counter must change only when the set of clubs in a slot
        changes -- not once per cross-club squad pair.
        """

        before = Counter(before_pairs)
        after = Counter(after_pairs)
        change = 0.0
        for pair in set(before) | set(after):
            delta = after.get(pair, 0) - before.get(pair, 0)
            if delta:
                change += self._adjust_club_pair(pair, delta)
        return change

    def _adjust_club_pair(self, pair: Tuple[ClubKey, ClubKey], delta_count: int) -> float:
        old_count = self.club_pair_counts.get(pair, 0)
        new_count = old_count + delta_count
        change = self._club_pair_contribution(pair, new_count) - self._club_pair_contribution(
            pair, old_count
        )
        if new_count <= 0:
            self.club_pair_counts.pop(pair, None)
        else:
            self.club_pair_counts[pair] = new_count
        return change

    def _adjust_exposure(self, subject: TeamIdentity, club: str, delta_count: int) -> float:
        key = (subject, club)
        old_count = self.exposure.get(key, 0)
        new_count = old_count + delta_count
        change = self._exposure_term(subject, club, new_count) - self._exposure_term(
            subject, club, old_count
        )
        if new_count <= 0:
            self.exposure.pop(key, None)
        else:
            self.exposure[key] = new_count
        return change

    def _adjust_club(self, slot_index: int, club: str, delta_count: int, age_group: str) -> float:
        counts = self.club_counts_by_slot[slot_index]
        old_count = counts.get(club, 0)
        new_count = old_count + delta_count
        change = self._club_contribution(age_group, new_count) - self._club_contribution(age_group, old_count)
        if new_count <= 0:
            counts.pop(club, None)
        else:
            counts[club] = new_count
        return change

    def _move_team_date(self, team: TeamIdentity, old_date: date, new_date: date) -> float:
        before = self._team_gap_contribution(team)
        counter = self.dates_by_team.setdefault(team, Counter())
        counter[old_date] -= 1
        if counter[old_date] <= 0:
            del counter[old_date]
        counter[new_date] += 1
        after = self._team_gap_contribution(team)
        return after - before

    def _reindex_arena(self, index: int, old_arena: Optional[str], old_date: date) -> None:
        if old_arena:
            bucket = self.arena_date_index.get((old_arena, old_date))
            if bucket is not None:
                bucket.discard(index)
                if not bucket:
                    del self.arena_date_index[(old_arena, old_date)]
        slot = self.slots[index]
        if slot.arena:
            self.arena_date_index.setdefault((slot.arena, slot.date), set()).add(index)
