"""Search state: feasibility lookups and moves with incremental scoring."""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional, Set, Tuple

from tournament_scheduler.stage3.search_counters import ObjectiveCounters
from tournament_scheduler.stage3.search_counts import ClubKey
from tournament_scheduler.stage3.search_objective import season_objective
from tournament_scheduler.stage3.search_slots import TeamIdentity, normalize_optional


class SearchState(ObjectiveCounters):
    """Incrementally-maintained objective total + feasibility indexes for the
    weighted-sum simulated-annealing search in :func:`optimize_candidate`.

    Rebuilding :func:`season_objective` from scratch and rescanning every slot for
    a feasibility check on every proposed move dominates Stage 3 v2
    optimizer runtime on a production-sized season (152 tournaments): most
    proposed moves touch only two tournaments and two teams. This class
    tracks the handful of counters/indexes each metric and feasibility check
    actually depends on (pair counts, per-slot club counts, per-team date
    multisets, an arena/date occupancy index) and updates only the entries a
    move touches, so per-step cost scales with the size of the *change*, not
    with the season size.

    Each ``apply_*`` method mutates the underlying slot(s) exactly like the
    (now-retired) standalone ``_apply_*`` helpers did, and returns the
    resulting change in the objective total (already added to
    :attr:`total`); calling the same method again with the same arguments is
    still its own inverse, so callers revert a rejected move exactly as
    before. With a canonical baseline present, ``host_club``/``arena``/
    ``start_time``/``date`` changes also move :attr:`total` through the
    folded-in change cost, so those moves return a delta too.

    :meth:`full_objective` recomputes :func:`season_objective` from the live slot
    state and is used only to cross-check correctness (see
    ``tests/test_stage3_optimizer.py``'s incremental-vs-full property tests
    and the ``debug_reference`` escape hatch below) -- never on the hot path.
    """

    # -- feasibility index reads ---------------------------------------------

    def has_team_on_date(self, team: TeamIdentity, when: date) -> bool:
        return self.dates_by_team.get(team, {}).get(when, 0) > 0

    def arena_bucket(self, arena: Optional[str], when: date) -> Set[int]:
        if not arena:
            return set()
        return self.arena_date_index.get((arena, when), set())

    # -- move application (mirrors the old standalone _apply_* helpers) ------

    def apply_team_swap(self, slot_a: int, pos_a: int, slot_b: int, pos_b: int) -> float:
        a, b = self.slots[slot_a], self.slots[slot_b]
        team_a = a.team_ids[pos_a]
        team_b = b.team_ids[pos_b]
        delta = 0.0
        affected_slots = [slot_a] if slot_a == slot_b else [slot_a, slot_b]
        before_club_pairs: List[Tuple[ClubKey, ClubKey]] = []
        for index in affected_slots:
            before_club_pairs.extend(self._slot_club_pairs(index))

        for i, other in enumerate(a.team_ids):
            if i == pos_a:
                continue
            delta += self._adjust_pair((other, team_a) if other < team_a else (team_a, other), -1)
            delta += self._adjust_pair((other, team_b) if other < team_b else (team_b, other), 1)
        for i, other in enumerate(b.team_ids):
            if i == pos_b:
                continue
            delta += self._adjust_pair((other, team_b) if other < team_b else (team_b, other), -1)
            delta += self._adjust_pair((other, team_a) if other < team_a else (team_a, other), 1)

        delta += self._adjust_club(slot_a, team_a[0], -1, a.age_group)
        delta += self._adjust_club(slot_a, team_b[0], 1, a.age_group)
        delta += self._adjust_club(slot_b, team_b[0], -1, b.age_group)
        delta += self._adjust_club(slot_b, team_a[0], 1, b.age_group)

        if a.date != b.date:
            delta += self._move_team_date(team_a, a.date, b.date)
            delta += self._move_team_date(team_b, b.date, a.date)

        a.team_ids[pos_a], b.team_ids[pos_b] = team_b, team_a
        a.changed = True
        b.changed = True
        after_club_pairs: List[Tuple[ClubKey, ClubKey]] = []
        for index in affected_slots:
            after_club_pairs.extend(self._slot_club_pairs(index))
        delta += self._apply_club_pair_changes(before_club_pairs, after_club_pairs)
        delta += self._refresh_slot_change(slot_a)
        delta += self._refresh_slot_change(slot_b)
        self.total += delta
        return delta

    def apply_date_swap(self, slot_a: int, slot_b: int) -> float:
        a, b = self.slots[slot_a], self.slots[slot_b]
        old_a_date, old_b_date = a.date, b.date
        delta = 0.0
        for team in a.team_ids:
            delta += self._move_team_date(team, old_a_date, old_b_date)
        for team in b.team_ids:
            delta += self._move_team_date(team, old_b_date, old_a_date)

        a.date, b.date = old_b_date, old_a_date
        self._reindex_arena(slot_a, a.arena, old_a_date)
        self._reindex_arena(slot_b, b.arena, old_b_date)
        a.date_changed = True
        b.date_changed = True
        delta += self._refresh_slot_change(slot_a)
        delta += self._refresh_slot_change(slot_b)
        self.total += delta
        return delta

    def move_date(self, index: int, new_date: date) -> float:
        """Move a single slot to *new_date*.

        Unlike :meth:`apply_date_swap`, this doesn't pair with another slot
        -- the caller draws *new_date* from the free calendar, not from
        another tournament's date. Calling this again with the slot's prior
        date is its own inverse, exactly like the other ``apply_*``/``move_*``
        methods, so a rejected proposal can be reverted the same way.
        """
        slot = self.slots[index]
        old_date = slot.date
        delta = 0.0
        for team in slot.team_ids:
            delta += self._move_team_date(team, old_date, new_date)
        slot.date = new_date
        self._reindex_arena(index, slot.arena, old_date)
        slot.date_changed = new_date.isoformat() != slot.tournament.get("date")
        delta += self._refresh_slot_change(index)
        self.total += delta
        return delta

    def move_host(self, index: int, new_host: Optional[str], new_arena: Optional[str]) -> float:
        # Host/arena are not fairness-objective inputs (only team_ids/dates
        # are), so without a canonical baseline this move does not change
        # :attr:`total` -- but with one, a host/arena change is a placement
        # change and must be scored, so it returns its change-cost delta.
        slot = self.slots[index]
        old_arena, old_date = slot.arena, slot.date
        slot.host_club = new_host
        slot.arena = new_arena
        slot.host_changed = (
            normalize_optional(new_host) != normalize_optional(slot.tournament.get("host_club"))
            or normalize_optional(new_arena) != normalize_optional(slot.tournament.get("arena"))
        )
        self._reindex_arena(index, old_arena, old_date)
        delta = self._refresh_slot_change(index)
        self.total += delta
        return delta

    def move_slot_time(self, index: int, new_time: Optional[str]) -> float:
        # start_time is likewise not a fairness-objective input, but it is a
        # placement field in the canonical change-cost model.
        slot = self.slots[index]
        slot.start_time = new_time
        slot.start_time_changed = normalize_optional(new_time) != normalize_optional(
            slot.tournament.get("start_time")
        )
        delta = self._refresh_slot_change(index)
        self.total += delta
        return delta

    def full_objective(
        self,
        base_weights: Dict[str, float],
        per_age_group: Optional[Dict[str, Dict[str, float]]] = None,
    ) -> float:
        """Reference recomputation from live slot state (debug/test only)."""
        return season_objective(
            self.slots,
            base_weights,
            per_age_group,
            baseline=self.baseline,
            change_weights=self.change_weights,
            change_scale=self.change_scale,
        )
