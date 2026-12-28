# Scheduling rule catalog

> **Generated** from `tournament_scheduler/rules/catalog.py` by
> `python3 scripts/render-rule-catalog.py`. Do not edit by hand.

This is the one compact, searchable answer to *what scheduling semantics exist, who
owns each one, and which semantics take precedence when they interact*. It is metadata
and navigation only: the deterministic implementations named by each entry remain the
executable truth.

Priority tiers order adoption regressions: hard (0), operational obligation (1), strong
goal (2), soft (3). A strong goal is a soft objective whose evidenced relaxation the
planner still optimises; prose that calls such a rule a "strong goal" means this tier,
while its classification remains `soft_objective`.

Search this page for a rule ID (for example `host_representation`,
`hosting_age_group_coverage`, `hosting_proportional_balance` or
`arena_interval_non_overlap`) to find the owning facade, its verifier and its tests
before editing code.

## Stable identity in deterministic outputs

The catalog is the one source of rule/objective identity, and the semantic/application
boundaries reuse it instead of re-deriving prose:

* verifier violations carry `rule_id` (attached by `annotate_violations`);
* `season findings` carry `rule_id` per finding plus a `counts_by_rule_id` summary
  (attached by `annotate_findings`);
* quality/score metrics in `compare_quality_scores` carry `objective_id` for every
  registered score path;
* the Regler/rules model carries `catalog_id` per per-run row.

`rule_id_for_verifier_code`, `rule_id_for_finding_code`, `rule_id_for_comparison_code` and
`rule_id_for_score_path` own the lookups; callers must not hard-code a second mapping.

## How to use this catalog

Before introducing a new rule because of a production failure, determine which case it is:

1. **Does a catalog entry already describe the intended semantic?** Fix the owning
   implementation/conformance; do not add another rule.
2. **Is the semantic correct but no legal repair is exposed?** Add an action/search
   capability under the existing `local_repair_options` boundary, not another hard rule.
3. **Is the candidate correct but state/resume is wrong?** Route to the stage-3
   session/lifecycle owner (not a hockey rule).
4. **Is the candidate correct but evidence/reporting is wrong?** Fix the evidence/report
   projection.
5. **Is this genuinely new operator policy?** Add/catalog it deliberately with
   classification, source and generic tests.

Production clubs/dates remain regression fixtures, never rule identities.

For hosting anomalies specifically, check in this order:

```text
Is club x age-group coverage satisfied or structurally impossible?
  -> Is assigned responsibility consistent with coverage + proportional target?
     -> Was responsibility preserved through placement/repair/search?
        -> Only then inspect lower-priority balance/placement quality.
```

## Classification vocabulary

| Classification | Meaning |
|---|---|
| `hard_constraint` | Legality boundary; a violation blocks validity (waivable only where declared). |
| `operational_obligation` | Must be satisfied or surfaced as unresolved manual work. |
| `soft_objective` | Optimized, but never justifies regressing a higher-priority obligation. |
| `operator_decision` | A deliberate operator/agent choice among valid alternatives. |
| `fact_evidence_semantic` | A classification/evidence fact feeding rules, not a rule itself. |

## Precedence

The catalog declares only the precedence that actually matters. For hosting:

```text
hard legality / host_representation
        -> hosting_age_group_coverage
           -> hosting_proportional_balance
              -> placement convenience / calendar quality
```

and responsibility preservation applies once a target is assigned:

```text
hosting target -> hosting_responsibility -> placement / repair / search
```

An agent must not compare two candidates solely by a lower-priority metric when one
candidate regresses a higher-priority operational obligation.

| Higher priority | Must precede |
|---|---|
| `host_representation` | `hosting_age_group_coverage` |
| `host_representation` | `hosting_proportional_balance` |
| `hosting_age_group_coverage` | `hosting_proportional_balance` |

## Hard constraints

| Rule ID | Tier | Meaning | Canonical owner | Verifier / measurement | Tests |
|---|---|---|---|---|---|
| `team_age_group_exact` | hard (0) | Every team participating in a tournament belongs to that tournament's age group. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `team_unique_in_tournament` | hard (0) | A team may appear at most once in a single tournament. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `team_unique_per_date` | hard (0) | A team may not be scheduled in two different tournaments on the same date. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `tournament_roster_shape` | hard (0) | A tournament has an admissible, avoidable-by-free participant shape: even teams and no pause/bye rounds (or the exact age-group team count where configured). An input-constrained scarce shape is surfaced separately, never as a soft preference. An active season/age-group participation withdrawal also makes the team ineligible for the whole age group until it is explicitly released. | `tournament_scheduler.shape.effective_shape` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_effective_tournament_shape.py`, `tests/test_planning_contract.py`, `tests/test_participant_removal.py` |
| `tournament_durable_identity` | hard (0) | Every active tournament carries exactly one non-empty durable id, active ids are unique, and every lineage, manual pin or operator-waiver reference names a known tournament id. Ids are opaque lifecycle identifiers and are never derived from mutable placement fields. Structural: never operator-waivable. | `tournament_scheduler.shape.identity` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_tournament_identity.py`, `tests/test_rule_catalog.py` |
| `club_hard_max` | hard (0) | At most three teams from one club may participate in one tournament. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `tournament_ice_booking_duration` | hard (0) | A tournament's configured ice_time_minutes is the complete hall occupancy window. It must be at least the actual rounds times round length plus the per-round changeover buffer. A proposed placement must also meet any governing per-series-round booking floor. A source-confirmed accepted booking interval below the planned round structure is recorded exactly at the reconciliation boundary and surfaced as a durable `ice_time_playing_minimum` feasibility finding (the plan must adapt, not the recorded booking), not a new-placement violation; it stays factual even when its format is operationally unusable. The governing floor (`ice_time_governing_minimum`) is a slot-search rule only: it applies when looking for an empty slot and is never a violation, finding, warning or follow-up when reconciling planned tournaments against booked ice or calendar evidence (booking status, calendar refresh, findings, audit, export, seal; ADR 0005 rule 4). | `tournament_scheduler.shape.occupancy` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_occupancy.py`, `tests/test_planning_contract.py`, `tests/test_stage1_config.py` |
| `arena_interval_non_overlap` | hard (0) | Two tournaments must never require the same arena in overlapping datetime intervals. A failure to evaluate the interval data is itself a blocking verification result, not a silent pass. | `tournament_scheduler.booking.arena_conflicts` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_arena_conflicts.py`, `tests/test_planning_contract.py` |
| `tournament_capacity` | hard (0) | A tournament must not exceed its configured participant capacity. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `tournament_min_size` | hard (0) | A tournament with enough registered teams in its age group must have at least three participants. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `parallel_capacity` | hard (0) | A tournament must not schedule more concurrent games than the configured parallel capacity. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `registered_teams_only` | hard (0) | Every RVV participant of a tournament must exist in the registered roster (guests are explicit, separate places). | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `valid_tournament_date` | hard (0) | A tournament must carry a parseable date; a missing/invalid date is structural corruption. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `date_within_window` | hard (0) | Every tournament date lies inside the configured planning/season window. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `holiday_date_admissible` | hard (0) | Tournaments must not be scheduled on canonically excluded holiday dates for the planning window. | `tournament_scheduler.planning.date_policy` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_holiday_date_policy.py` |
| `banned_dates_not_used` | hard (0) | Tournaments must not be scheduled on an operator-banned global date. | `tournament_scheduler.season.banned_dates` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_canonical_banned_dates.py` |
| `excluded_host_club_not_used` | hard (0) | A club explicitly excluded as host for a scope must not host there. | `tournament_scheduler.planning.contract` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_planning_contract.py` |
| `host_representation` | hard (0) | A tournament's host club must be represented by its own participating team (shared/joint registrations count for either constituent). This is the hard representation invariant; proportional hosting balance is a separate soft objective. | `tournament_scheduler.hosting.representation` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_stage3_optimizer_host_representation.py`, `tests/test_host_team_missing_repair.py` |
| `locked_date_preserved` | hard (0) | A canonical locked date must still have a scheduled tournament. | `tournament_scheduler.season.baseline_overlay` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_canonical_baseline.py` |
| `pinned_tournament_preserved` | hard (0) | A pinned tournament id must remain present in the candidate. | `tournament_scheduler.season.baseline_overlay` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_canonical_baseline.py` |
| `canonical_locked_tournament_preserved` | hard (0) | An approved/placement-locked canonical tournament must not be dropped by replanning. | `tournament_scheduler.season.baseline_overlay` | `tournament_scheduler.season.baseline_overlay.verify_canonical_locks` | `tests/test_canonical_baseline.py` |
| `canonical_placement_preserved` | hard (0) | A placement-locked canonical tournament keeps its protected placement fields. | `tournament_scheduler.season.baseline_overlay` | `tournament_scheduler.season.baseline_overlay.verify_canonical_locks` | `tests/test_canonical_baseline.py`, `tests/test_approval_lifecycle.py` |
| `canonical_participants_preserved` | hard (0) | A participant-locked canonical tournament keeps its protected participant list. | `tournament_scheduler.season.baseline_overlay` | `tournament_scheduler.season.baseline_overlay.verify_canonical_locks` | `tests/test_canonical_baseline.py`, `tests/test_approval_lifecycle.py` |
| `completed_dates_closed_to_repair` | hard (0) | A repair must not add or move a tournament to a day before its explicit reference day. | `tournament_scheduler.season.completed_tournaments` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_completed_tournament_protection.py` |
| `played_tournament_preserved` | hard (0) | A tournament dated before today keeps its placement, length, roster, guest places and cancellation, and no tournament is added or moved to a day already past, unless an operator records a correction with a reason. | `tournament_scheduler.season.completed_tournaments` | `tournament_scheduler.application.canonical_season.played_lock` | `tests/test_played_lock.py` |
| `accepted_change_protection` | hard (0) | The protected intent of an accepted maintenance change (a team's must/must-not participation, or an accepted placement field) survives later canonical mutations until an operator explicitly releases or supersedes it. A protection guards the exact result of one accepted change; it is neither the semantic request nor a baseline approval lock. | `tournament_scheduler.season.change_protections` | `tournament_scheduler.season.change_protections.protection_violations` | `tests/test_season_state.py` |
| `participation_hard_max` | hard (0) | An explicitly configured participation hard maximum is a legality boundary and is operator-waivable. It is separate from the ordinary participation target, which is a soft objective and never a hard cap. | `tournament_scheduler.participation.targets` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_participation_targets.py`, `tests/test_operator_waivers.py` |
| `game_team_membership` | hard (0) | Every exported game is between two declared participants of its tournament. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `valid_game_record` | hard (0) | Every exported game record is a well-formed object with distinct participants. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `game_round_integrity` | hard (0) | Every exported game has a valid positive round number. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `game_integrity_ambiguous_participants` | hard (0) | A tournament's participant labels must be present and unique before game integrity can be judged. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `round_robin_pairing` | hard (0) | A round-robin tournament plays every required pairing exactly once. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `team_unique_per_round` | hard (0) | A team plays at most one game per round. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `tournament_round_count` | hard (0) | A limited-rounds tournament produces exactly the effective configured round count. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `intra_club_game_minimum` | hard (0) | Same-club matchups are limited to the minimum required by the limited-rounds format. | `tournament_scheduler.planning.verification` | `tournament_scheduler.planning.verification.verify_final_candidate` | `tests/test_final_verification.py` |
| `request_team_unavailable` | hard (0) | A durable operator request constraint: the team must not play inside its declared unavailable date range. | `tournament_scheduler.season.request_constraints` | `tournament_scheduler.season.request_constraints.request_constraint_violations` | `tests/test_request_constraints.py` |
| `request_minimum_gap` | hard (0) | A durable operator request constraint: the team must keep at least the requested days between tournaments. | `tournament_scheduler.season.request_constraints` | `tournament_scheduler.season.request_constraints.request_constraint_violations` | `tests/test_request_constraints.py` |
| `request_opponent_avoidance` | hard (0) | A durable operator request constraint: two teams must not meet inside the declared date range. | `tournament_scheduler.season.request_constraints` | `tournament_scheduler.season.request_constraints.request_constraint_violations` | `tests/test_request_constraints.py` |
| `request_rink_closed` | hard (0) | A durable operator request constraint: no tournament is played in the rink while it is closed. | `tournament_scheduler.season.request_constraints` | `tournament_scheduler.season.request_constraints.request_constraint_violations` | `tests/test_rink_closure.py` |

## Operational obligations

| Rule ID | Tier | Meaning | Canonical owner | Verifier / measurement | Tests |
|---|---|---|---|---|---|
| `hosting_age_group_coverage` | operational obligation (1) | For every (club, age_group) with at least one eligible team, the club receives at least one hosting responsibility in that age group during the season whenever the number of tournaments makes it mathematically possible. A durable, age-group withdrawal removes the retiring team from that eligible pool, so it no longer creates a hosting obligation no operation could satisfy. This is club x age-group coverage, not aggregate club hosting. A structural shortfall (fewer tournaments than clubs needing coverage) is surfaced explicitly, never hidden as a soft imbalance. | `tournament_scheduler.hosting.coverage.hosting_targets_with_coverage_floor` | `tournament_scheduler.hosting.coverage.hosting_coverage_matrix` | `tests/test_hosting_coverage.py`, `tests/test_hosting_same_age_repair.py` |
| `hosting_responsibility` | operational obligation (1) | Once a hosting responsibility is assigned, calendar convenience must not silently transfer it to another club. If the responsible host has no verified automatic slot, the responsibility is preserved and the tournament becomes MANUAL PLACEMENT REQUIRED rather than moving the burden. This is a cross-path invariant over placement/repair/search. | `tournament_scheduler.hosting.responsibility` | `tournament_scheduler.hosting.responsibility.hosting_responsibility_facts` | `tests/test_hosting_responsibility.py` |
| `tournament_placement_obligation` | operational obligation (1) | A scheduled tournament's host is chosen among its participants; when no legal and trustworthy slot exists for the responsible host, the obligation stays unresolved for manual placement instead of being given to an unrelated club. | `tournament_scheduler.placement.normalization` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_placement_normalization.py`, `tests/test_unplaced_placement_repair.py` |
| `guest_reservation_integrity` | operational obligation (1) | A reserved guest place is a deliberate capacity reservation that counts toward capacity/ice-time shape but never toward RVV participation, hosting, fairness or travel; participant optimization/repair cannot consume it. | `tournament_scheduler.shape.guest_slots` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_guest_slots.py` |

## Soft objectives

| Rule ID | Tier | Meaning | Canonical owner | Verifier / measurement | Tests |
|---|---|---|---|---|---|
| `hosting_proportional_balance` | strong goal (2) | After the age-group coverage floor is satisfied (or a structural shortfall is explicitly surfaced), remaining hosting responsibility is distributed roughly in proportion to eligible team counts. This objective is secondary to coverage: a larger club may legitimately under-host relative to its proportional target so a smaller club gets its first responsibility. | `tournament_scheduler.hosting.coverage.hosting_balance_matrix` | `tournament_scheduler.hosting.coverage.material_hosting_balance_imbalances` | `tests/test_hosting_coverage.py` |
| `participation_target` | strong goal (2) | The configured per-team/per-half tournament participation target is a desired optimization goal with evidenced relaxation, not an unconditional obligation or hard bound. Attainment is optimized within real season capacity; a capacity-constrained miss is not itself a planning failure. | `tournament_scheduler.participation.targets` | `tournament_scheduler.participation.targets.evaluate_participation` | `tests/test_participation_targets.py` |
| `intra_club_participation_distribution` | soft (3) | Within a multi-team club and age group, participation is rotated evenly across the club's sibling team labels. An aggregate-complete but label-uneven pool is a distribution imbalance, not a missing participation opportunity. | `tournament_scheduler.participation.targets` | `tournament_scheduler.participation.targets` | `tests/test_participation_targets.py`, `tests/test_intra_club_distribution.py` |
| `home_representation` | strong goal (2) | When a multi-team club hosts a tournament, the club's sibling teams take turns representing it. A spread of 0-1 is balanced; hosting coverage/balance is unchanged by which sibling shows up. | `tournament_scheduler.participation.home_representation` | `tournament_scheduler.participation.home_representation` | `tests/test_home_representation.py` |
| `opponent_repetition` | soft (3) | Teams should meet diverse opponents; repeated pairings beyond the configured expectation are minimized. The primary opponent identity is the opposing club within an age group, not the exact squad label, so a swap between sibling squads is not a new opponent. Exact squad-pair counts remain available as diagnostics. | `tournament_scheduler.scoring.quality_objectives` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_quality_objectives.py` |
| `opponent_club_diversity` | soft (3) | Each individual squad should meet a variety of opposing clubs within its age group. Exposure to one club is normalized by that club's squad supply, so a large multi-squad club is not penalized merely for supplying more opponents, while genuinely concentrated exposure remains visible. | `tournament_scheduler.participation.opponent_diversity` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_opponent_diversity.py` |
| `inter_club_diversity` | soft (3) | Tournaments should mix teams across clubs rather than concentrating same-club matchups. | `tournament_scheduler.scoring.quality_objectives` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_quality_objectives.py` |
| `temporal_spacing` | soft (3) | A fixed team's tournaments, or the distributable load of an explicitly rotatable sibling pool, should be spaced sensibly; very short turnaround gaps are minimized. | `tournament_scheduler.participation.team_schedule_quality` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_team_schedule_quality.py`, `tests/test_fairness_temporal.py` |
| `rotatable_participant_pool` | soft (3) | Only explicitly declared club + age-group sibling pools may distribute participant opportunities across labels; unavoidable congestion, deprivation, and extreme label imbalance remain regressions. | `tournament_scheduler.participation.participant_pool_consequences` | `tournament_scheduler.participation.team_schedule_quality` | `tests/test_team_schedule_quality.py`, `tests/test_season_state.py` |
| `temporal_coverage` | soft (3) | A team's tournaments should cover the season rather than cluster in one stretch. | `tournament_scheduler.participation.temporal_coverage` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_temporal_coverage.py` |
| `travel_distance` | soft (3) | Estimated team travel between home and away arenas should be kept reasonable. | `tournament_scheduler.clubs.distances` | `tournament_scheduler.planning.contract.score_candidate` | `tests/test_club_distances.py` |

## Operator decisions

| Rule ID | Tier | Meaning | Canonical owner | Verifier / measurement | Tests |
|---|---|---|---|---|---|
| `shared_host_choice` | soft (3) | A joint registration such as Kongsberg/Tønsberg can genuinely require a contextual choice of which constituent physically carries the shared hosting responsibility. This is the limited case where agent/operator judgment over deterministic registration facts is legitimate. | `tournament_scheduler.hosting.shared_decision` | `tournament_scheduler.hosting.coverage.shared_registration_facts` | `tests/test_shared_host_decision.py` |
| `operator_waiver` | soft (3) | An authorized operator may explicitly waive a classified hard planning rule for a precise scope. The planner/agent may suggest but never create or broaden a waiver; waived violations stay visible and downgrade publication readiness. | `tournament_scheduler.season.waivers` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_operator_waivers.py` |
| `operator_accepted_participation_deviation` | soft (3) | An operator may deliberately live with a bounded participation deviation. The acceptance never changes the target or the schedule, is bound to the deviation scope/magnitude and becomes stale when the target changes or the deviation worsens. | `tournament_scheduler.participation.targets` | `tournament_scheduler.participation.targets.evidence_covers_deviation` | `tests/test_participation_targets.py`, `tests/test_season_maintenance.py` |
| `canonical_move_preconditions` | soft (3) | A canonical move requires a known, active tournament and a valid placement inside the planning window. Crossing the planning half requires explicit operator permission. Read-only diagnostic collection cannot grant that permission. | `tournament_scheduler.application.canonical_season.move_construction` | — | `tests/test_slot_candidates.py`, `tests/test_canonical_batch_maintenance.py` |
| `manual_placement_opt_in` | soft (3) | An automatic canonical mutation may not newly introduce a fixed-busy, manual/untrusted-calendar or host-confirmation placement. Only an operator exception for that exact placement, naming the overridden rules, reason and source, authorizes it; it is never inherited by another placement and is not a booking confirmation. | `tournament_scheduler.season.acceptability` | `tournament_scheduler.season.acceptability` | `tests/test_operational_acceptability.py`, `tests/test_placement_exceptions.py` |
| `guest_slot_reservation` | soft (3) | The operator reserves guest places as intent; the selection among legal alternatives is recorded as a decision. | `tournament_scheduler.shape.guest_slots` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_guest_slots.py` |
| `season_quality_baseline` | soft (3) | An operator may accept the current set and severity of non-hard findings as the season's regression reference. The baseline records stable finding ids and measurements (never aggregate counts alone), so later maintenance classifies fresh findings as known/improved/resolved/regressed/new. It never suppresses hard verification failures and never changes the schedule. | `tournament_scheduler.season.accepted_baseline` | `tournament_scheduler.planning.contract.verify_candidate` | `tests/test_season_baseline.py` |
| `operator_banned_date` | soft (3) | The operator may ban a global date as unusable for every tournament; the ban is durable policy, not a one-off. | `tournament_scheduler.season.banned_dates` | — | `tests/test_canonical_banned_dates.py` |
| `operator_holiday_date_exception` | soft (3) | The operator may allow one date that is excluded only by the derived holiday/date policy; the exception does not override explicit banned dates. | `tournament_scheduler.season.holiday_exceptions` | — | `tests/test_holiday_date_policy.py` |
| `operator_ice_time_override` | soft (3) | The operator may bind a host-confirmed per-tournament occupied duration that differs from the age-group default. Direct manual overrides are explicit, revision-bound and may not go below the actual-round format minimum or governing booking floor. An accepted authoritative calendar association may also bind the source event's exact interval first and surface any format/governing feasibility concern separately. | `tournament_scheduler.season.ice_time_overrides` | — | `tests/test_ice_time_overrides.py` |

## Fact / evidence semantics

| Rule ID | Tier | Meaning | Canonical owner | Verifier / measurement | Tests |
|---|---|---|---|---|---|
| `calendar_source_trust` | soft (3) | A per-club calendar is only trustworthy when the configured source produced usable evidence this run. A 'known' status does not prove every candidate time is free; an untrusted calendar, or a day that a trusted calendar was not completely read for, yields manual placement, never a silent pass. | `tournament_scheduler.pipeline.source_health` | `tournament_scheduler.booking.calendar_date_support` | `tests/test_source_health.py`, `tests/test_calendar_availability.py` |
| `club_venue_profile` | soft (3) | Durable club-specific venue resource footprints and internal-allocation availability are validated, evidence-backed repository profiles shared by planning, conflict checking and booking reconciliation; a club without a profile keeps generic behavior. | `tournament_scheduler.clubs.profiles` | `tournament_scheduler.booking.ice_resources / tournament_scheduler.booking.calendar_availability` | `tests/test_club_profiles.py`, `tests/test_ice_resource_assessment.py`, `tests/test_sandefjord_allocation.py` |
| `calendar_interval_classification` | soft (3) | A host's calendar interval is classified fixed_busy (hard external conflict), movable_busy (host-controlled, requires host confirmation), club_controlled_available (profile-authorized internal allocation, not scraper-proven free), or unclassified. The classification is policy evidence, not a scheduling rule in itself. A promoted season may also carry an explicit event-to-tournament booking association overlay that makes one fixed event non-conflicting only for the associated tournament while that event still covers the tournament's current canonical occupied interval. | `tournament_scheduler.booking.calendar_availability / tournament_scheduler.booking.calendar_bookings` | `tournament_scheduler.planning.contract.external_calendar_conflict` | `tests/test_calendar_availability.py`, `tests/test_movable_capacity_repair.py`, `tests/test_approval_lifecycle.py` |
| `club_pool_classification` | soft (3) | For each club x age group x scope, the registered teams' aggregate target/actual is classified as complete / intra_club_distribution / minor\|material_club_pool_shortfall / single_team_deviation / over_target. The classification is the single source of truth for whether a residual is a genuine player-pool shortage. | `tournament_scheduler.participation.targets` | — | `tests/test_participation_targets.py` |
| `search_coverage_evidence` | soft (3) | A bounded repair/search result records what was actually tried: option_available, search_incomplete, bounded_search_exhausted, proven_infeasible or inapplicable, bound to a search capability/version. Zero options means only that this search found none, never proof of global infeasibility. | `tournament_scheduler.repair.capability` | — | `tests/test_search_neighborhood_repair.py` |
| `approval_lifecycle` | soft (3) | Operator approvals/locks live in decisions.json separately from schedule facts. A changed placement fingerprint becomes a stale approval whose lock is dropped; a participant-locked approval also stales when its roster/game structure changes. An approval whose tournament is gone becomes orphaned. Both require re-review. | `tournament_scheduler.season.baseline_overlay` | — | `tests/test_approval_lifecycle.py`, `tests/test_canonical_baseline.py` |
| `verification_completeness` | soft (3) | Verification reports which checks were skipped because their required input was unavailable. An incomplete verification is never a pass. | `tournament_scheduler.planning.contract` | — | `tests/test_planning_contract.py` |

## Stable ID map

| Emitted code / score path | Rule / objective ID |
|---|---|
| `age_group_mismatch` (verifier) | `team_age_group_exact` |
| `duplicate_team_in_tournament` (verifier) | `team_unique_in_tournament` |
| `duplicate_participation_same_date` (verifier) | `team_unique_per_date` |
| `bye_team_not_allowed` (verifier) | `tournament_roster_shape` |
| `withdrawn_team_participating` (verifier) | `tournament_roster_shape` |
| `missing_tournament_id` (verifier) | `tournament_durable_identity` |
| `duplicate_tournament_id` (verifier) | `tournament_durable_identity` |
| `unknown_lineage_tournament_id` (verifier) | `tournament_durable_identity` |
| `unknown_pinned_tournament_id` (verifier) | `tournament_durable_identity` |
| `unknown_waiver_tournament_id` (verifier) | `tournament_durable_identity` |
| `club_hard_max_exceeded` (verifier) | `club_hard_max` |
| `ice_time_playing_minimum` (verifier) | `tournament_ice_booking_duration` |
| `ice_time_governing_minimum` (verifier) | `tournament_ice_booking_duration` |
| `arena_interval_conflict` (verifier) | `arena_interval_non_overlap` |
| `arena_interval_check_failed` (verifier) | `arena_interval_non_overlap` |
| `tournament_over_capacity` (verifier) | `tournament_capacity` |
| `tournament_under_minimum` (verifier) | `tournament_min_size` |
| `parallel_capacity_exceeded` (verifier) | `parallel_capacity` |
| `unregistered_team` (verifier) | `registered_teams_only` |
| `invalid_date` (verifier) | `valid_tournament_date` |
| `date_outside_window` (verifier) | `date_within_window` |
| `holiday_date_used` (verifier) | `holiday_date_admissible` |
| `banned_date_used` (verifier) | `banned_dates_not_used` |
| `excluded_host_club_used` (verifier) | `excluded_host_club_not_used` |
| `host_team_missing` (verifier) | `host_representation` |
| `locked_date_missing` (verifier) | `locked_date_preserved` |
| `pinned_tournament_missing` (verifier) | `pinned_tournament_preserved` |
| `canonical_locked_tournament_missing` (verifier) | `canonical_locked_tournament_preserved` |
| `canonical_placement_locked` (verifier) | `canonical_placement_preserved` |
| `canonical_participants_locked` (verifier) | `canonical_participants_preserved` |
| `completed_date_used` (verifier) | `completed_dates_closed_to_repair` |
| `played_tournament_changed` (verifier) | `played_tournament_preserved` |
| `change_protection_violation` (verifier) | `accepted_change_protection` |
| `participation_hard_max_exceeded` (verifier) | `participation_hard_max` |
| `game_team_not_participant` (verifier) | `game_team_membership` |
| `invalid_game_record` (verifier) | `valid_game_record` |
| `invalid_game_round` (verifier) | `game_round_integrity` |
| `game_integrity_ambiguous_participants` (verifier) | `game_integrity_ambiguous_participants` |
| `round_robin_missing_pair` (verifier) | `round_robin_pairing` |
| `round_robin_duplicate_pair` (verifier) | `round_robin_pairing` |
| `team_double_booked_in_round` (verifier) | `team_unique_per_round` |
| `configured_round_count_mismatch` (verifier) | `tournament_round_count` |
| `avoidable_same_club_matchup` (verifier) | `intra_club_game_minimum` |
| `team_unavailable` (verifier) | `request_team_unavailable` |
| `minimum_gap` (verifier) | `request_minimum_gap` |
| `opponent_avoidance` (verifier) | `request_opponent_avoidance` |
| `rink_closed` (verifier) | `request_rink_closed` |
| `guest_reservation_integrity` (verifier) | `guest_reservation_integrity` |
| `stale_approval` (verifier) | `approval_lifecycle` |
| `orphaned_approval` (verifier) | `approval_lifecycle` |
| `input_constrained_shape` (finding) | `tournament_roster_shape` |
| `booking_feasibility_warnings` (finding) | `tournament_ice_booking_duration` |
| `unresolved_hosting_obligations` (finding) | `hosting_age_group_coverage` |
| `unresolved_hosting` (finding) | `hosting_age_group_coverage` |
| `unresolved_hosting_obligation` (finding) | `hosting_age_group_coverage` |
| `unexplained_hosting_responsibility_transfer` (finding) | `hosting_responsibility` |
| `unplaced_placement` (finding) | `tournament_placement_obligation` |
| `unplaced_tournament_placement` (finding) | `tournament_placement_obligation` |
| `tournament_placement_shortfall` (finding) | `tournament_placement_obligation` |
| `completed_tournament_placement_shortfall` (finding) | `tournament_placement_obligation` |
| `planning_phase_placement_leftovers` (finding) | `tournament_placement_obligation` |
| `hosting_balance_imbalances` (finding) | `hosting_proportional_balance` |
| `hosting_balance_imbalance` (finding) | `hosting_proportional_balance` |
| `participation_target_deviation` (finding) | `participation_target` |
| `participation_shortfalls` (finding) | `participation_target` |
| `settled_participation_shortfalls` (finding) | `participation_target` |
| `completed_participation_shortfalls` (finding) | `participation_target` |
| `participation_deviation` (finding) | `participation_target` |
| `intra_club_participation_distribution` (finding) | `intra_club_participation_distribution` |
| `home_representation` (finding) | `home_representation` |
| `home_representation_skew` (finding) | `home_representation` |
| `temporal_clustering` (finding) | `temporal_spacing` |
| `operator_waivers` (finding) | `operator_waiver` |
| `crosses_planning_half` (finding) | `canonical_move_preconditions` |
| `move_precondition` (finding) | `canonical_move_preconditions` |
| `manual_placement` (finding) | `manual_placement_opt_in` |
| `manual_calendar_placements` (finding) | `calendar_source_trust` |
| `external_calendar_conflicts` (finding) | `calendar_interval_classification` |
| `manual_external_conflict_placements` (finding) | `calendar_interval_classification` |
| `movable_host_confirmation_required` (finding) | `calendar_interval_classification` |
| `movable_capacity_opportunity` (finding) | `calendar_interval_classification` |
| `duplicate_calendar_booking_association` (finding) | `calendar_interval_classification` |
| `stale_calendar_booking_association` (finding) | `calendar_interval_classification` |
| `bounded_search_exhausted` (finding) | `search_coverage_evidence` |
| `proven_infeasible` (finding) | `search_coverage_evidence` |
| `search_incomplete` (finding) | `search_coverage_evidence` |
| `stale_approvals` (finding) | `approval_lifecycle` |
| `orphaned_approvals` (finding) | `approval_lifecycle` |
| `incomplete_verification` (finding) | `verification_completeness` |
| `unresolved_hosting_obligation_worse` (comparison) | `hosting_age_group_coverage` |
| `hosting_balance_worse` (comparison) | `hosting_proportional_balance` |
| `participation_target_deviation_worse` (comparison) | `participation_target` |
| `club_pool_shortfall_worse` (comparison) | `participation_target` |
| `avoidable_participation_worse` (comparison) | `participation_target` |
| `participation_count_changed` (comparison) | `participation_target` |
| `participation_shortfall_worsened` (comparison) | `participation_target` |
| `home_representation_worse` (comparison) | `home_representation` |
| `club_pair_repetition_worse` (comparison) | `opponent_repetition` |
| `fewer_unique_opponents` (comparison) | `opponent_repetition` |
| `more_repeated_opponent_excess` (comparison) | `opponent_repetition` |
| `more_concentrated_club_exposure` (comparison) | `opponent_club_diversity` |
| `fewer_unique_opponent_clubs` (comparison) | `opponent_club_diversity` |
| `fewer_distinct_opponent_clubs` (comparison) | `opponent_club_diversity` |
| `opponent_measure_changed` (comparison) | `opponent_club_diversity` |
| `same_club_clustering_worse` (comparison) | `inter_club_diversity` |
| `inter_club_coverage_worse` (comparison) | `inter_club_diversity` |
| `more_gaps_under_7_days` (comparison) | `temporal_spacing` |
| `more_gaps_under_14_days` (comparison) | `temporal_spacing` |
| `more_unavoidable_same_day_pool_load` (comparison) | `rotatable_participant_pool` |
| `more_unavoidable_back_to_back_days` (comparison) | `rotatable_participant_pool` |
| `more_unavoidable_consecutive_weekends` (comparison) | `rotatable_participant_pool` |
| `exact_label_regression_distributable_in_pool` (comparison) | `rotatable_participant_pool` |
| `sibling_label_imbalance_worse` (comparison) | `rotatable_participant_pool` |
| `extreme_sibling_label_imbalance` (comparison) | `rotatable_participant_pool` |
| `severe_sibling_deprivation` (comparison) | `rotatable_participant_pool` |
| `temporal_coverage_materially_worse` (comparison) | `temporal_coverage` |
| `temporal_offenders_worse` (comparison) | `temporal_coverage` |
| `temporal_coverage_worse` (comparison) | `temporal_coverage` |
| `travel_materially_worse` (comparison) | `travel_distance` |
| `travel_worse` (comparison) | `travel_distance` |
| `hosting.unresolved_obligations_count` (score) | `hosting_age_group_coverage` |
| `hosting.spread` (score) | `hosting_proportional_balance` |
| `participation.spread` (score) | `participation_target` |
| `participation.club_pool_unresolved_avoidable_deviation_count` (score) | `participation_target` |
| `participation.club_pool_unresolved_shortfall_count` (score) | `participation_target` |
| `participation.club_pool_unresolved_season_total_absolute_deviation` (score) | `participation_target` |
| `participation.club_pool_unresolved_max_team_season_deviation` (score) | `participation_target` |
| `participation.club_pool_unresolved_half_total_absolute_deviation` (score) | `participation_target` |
| `participation.club_pool_unresolved_max_team_half_deviation` (score) | `participation_target` |
| `home_representation.max_material_spread` (score) | `home_representation` |
| `home_representation.material_skew_pool_count` (score) | `home_representation` |
| `opponent_diversity.unique_pairs` (score) | `opponent_repetition` |
| `opponent_diversity.pairwise_novelty` (score) | `opponent_repetition` |
| `opponent_diversity.max_pair_repeat` (score) | `opponent_repetition` |
| `opponent_diversity.pairs_meeting_3_plus` (score) | `opponent_repetition` |
| `opponent_diversity.max_club_pair_repeat` (score) | `opponent_repetition` |
| `opponent_diversity.club_pairs_meeting_3_plus` (score) | `opponent_repetition` |
| `opponent_diversity.min_distinct_opponent_clubs` (score) | `opponent_club_diversity` |
| `opponent_diversity.max_club_exposure_index` (score) | `opponent_club_diversity` |
| `opponent_diversity.inter_club_diversity` (score) | `inter_club_diversity` |
| `opponent_diversity.same_club_pairing_count` (score) | `inter_club_diversity` |
| `opponent_diversity.max_same_club_teams_per_tournament` (score) | `inter_club_diversity` |
| `opponent_diversity.club_count_excess_over_2` (score) | `inter_club_diversity` |
| `opponent_diversity.tournaments_with_3plus_same_club` (score) | `inter_club_diversity` |
| `turnaround.min_turnaround_days` (score) | `temporal_spacing` |
| `turnaround.gaps_under_days.7` (score) | `temporal_spacing` |
| `turnaround.gaps_under_days.14` (score) | `temporal_spacing` |
| `temporal.max_gap_days` (score) | `temporal_coverage` |
| `temporal.offenders_count` (score) | `temporal_coverage` |
| `travel` (score) | `travel_distance` |

## Entry details

### `team_age_group_exact`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Every team participating in a tournament belongs to that tournament's age group.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** planning_problem.teams[].age_group + candidate tournament age_group  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `age_group_mismatch` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_selection` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`, `rules_model age_group_exact_match`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `team_unique_in_tournament`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A team may appear at most once in a single tournament.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** candidate tournament roster  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `duplicate_team_in_tournament` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_selection` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `team_unique_per_date`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A team may not be scheduled in two different tournaments on the same date.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** candidate tournament dates + roster  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `duplicate_participation_same_date` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_selection` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`, `rules_model no_same_date_double_participation`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `tournament_roster_shape`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A tournament has an admissible, avoidable-by-free participant shape: even teams and no pause/bye rounds (or the exact age-group team count where configured). An input-constrained scarce shape is surfaced separately, never as a soft preference. An active season/age-group participation withdrawal also makes the team ineligible for the whole age group until it is explicitly released.  
**Canonical owner:** `tournament_scheduler.shape.effective_shape`  
**Input / fact source:** planning_problem registered pool + rounds_per_tournament, reduced for the age group by durable, revision-bound participation_withdrawals records (tournament_scheduler.participation.withdrawals) until an explicit verified release; the registered roster is never rewritten  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `bye_team_not_allowed`, `withdrawn_team_participating` · finding `input_constrained_shape` · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_roster_sizing`, `tournament_scheduler.application.canonical_season.withdrawal` · search `tournament_scheduler.repair.participant_roster`  
**Evidence / report:** `verify_candidate.violations`, `verify_candidate.input_constrained_shapes`  
**Tests:** `tests/test_effective_tournament_shape.py`, `tests/test_planning_contract.py`, `tests/test_participant_removal.py`  
**Precedence:** precedes — · depends on —

### `tournament_durable_identity`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** Every active tournament carries exactly one non-empty durable id, active ids are unique, and every lineage, manual pin or operator-waiver reference names a known tournament id. Ids are opaque lifecycle identifiers and are never derived from mutable placement fields. Structural: never operator-waivable.  
**Canonical owner:** `tournament_scheduler.shape.identity`  
**Input / fact source:** candidate tournaments[].id/derived_from, identity_registry, manual_adjustments, operator_waivers scope  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `missing_tournament_id`, `duplicate_tournament_id`, `unknown_lineage_tournament_id`, `unknown_pinned_tournament_id`, `unknown_waiver_tournament_id` · finding — · score —  
**Providers:** mutation `tournament_scheduler.pipeline.tournament_updater`, `tournament_scheduler.planning.season_planner` · search —  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_tournament_identity.py`, `tests/test_rule_catalog.py`  
**Precedence:** precedes — · depends on —

### `club_hard_max`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** At most three teams from one club may participate in one tournament.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** candidate tournament roster club labels  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `club_hard_max_exceeded` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_selection` · search `tournament_scheduler.repair.search_neighborhood`, `tournament_scheduler.stage3.cpsat_club_cap`  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `tournament_ice_booking_duration`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A tournament's configured ice_time_minutes is the complete hall occupancy window. It must be at least the actual rounds times round length plus the per-round changeover buffer. A proposed placement must also meet any governing per-series-round booking floor. A source-confirmed accepted booking interval below the planned round structure is recorded exactly at the reconciliation boundary and surfaced as a durable `ice_time_playing_minimum` feasibility finding (the plan must adapt, not the recorded booking), not a new-placement violation; it stays factual even when its format is operationally unusable. The governing floor (`ice_time_governing_minimum`) is a slot-search rule only: it applies when looking for an empty slot and is never a violation, finding, warning or follow-up when reconciling planned tournaments against booked ice or calendar evidence (booking status, calendar refresh, findings, audit, export, seal; ADR 0005 rule 4).  
**Canonical owner:** `tournament_scheduler.shape.occupancy`  
**Input / fact source:** planning_problem ice_time_minutes + round_length_minutes + generated round count  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `ice_time_playing_minimum`, `ice_time_governing_minimum` · finding `booking_feasibility_warnings` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`, `verify_final_candidate.booking_feasibility_warnings`  
**Tests:** `tests/test_occupancy.py`, `tests/test_planning_contract.py`, `tests/test_stage1_config.py`  
**Precedence:** precedes — · depends on —

### `arena_interval_non_overlap`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Two tournaments must never require the same arena in overlapping datetime intervals. A failure to evaluate the interval data is itself a blocking verification result, not a silent pass.  
**Canonical owner:** `tournament_scheduler.booking.arena_conflicts`  
**Input / fact source:** candidate start_time/duration + arena identity  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `arena_interval_conflict`, `arena_interval_check_failed` · finding — · score —  
**Providers:** mutation `tournament_scheduler.booking.arena_conflict_decision`, `tournament_scheduler.repair.date_policy_relocation` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`, `plan.arena_day_collisions`, `rules_model arena_day_collisions`  
**Tests:** `tests/test_arena_conflicts.py`, `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `tournament_capacity`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A tournament must not exceed its configured participant capacity.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** planning_problem tournament sizing config  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `tournament_over_capacity` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_roster_sizing` · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model tournament_capacity`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `tournament_min_size`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A tournament with enough registered teams in its age group must have at least three participants.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** planning_problem registered pool + candidate capacity  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `tournament_under_minimum` · finding — · score —  
**Providers:** mutation `tournament_scheduler.repair.underfilled_roster` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `parallel_capacity`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A tournament must not schedule more concurrent games than the configured parallel capacity.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** planning_problem parallel_games + generated games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `parallel_capacity_exceeded` · finding — · score —  
**Providers:** mutation `tournament_scheduler.shape.game_generation` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `registered_teams_only`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Every RVV participant of a tournament must exist in the registered roster (guests are explicit, separate places).  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** planning_problem.teams  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `unregistered_team` · finding — · score —  
**Providers:** mutation `tournament_scheduler.planning.participant_selection` · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model registered_teams_only`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `valid_tournament_date`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A tournament must carry a parseable date; a missing/invalid date is structural corruption.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** candidate tournament date  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `invalid_date` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `date_within_window`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Every tournament date lies inside the configured planning/season window.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** planning_problem start/end date  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `date_outside_window` · finding — · score —  
**Providers:** mutation `tournament_scheduler.repair.date_policy_relocation` · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model date_within_planning_window`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `holiday_date_admissible`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Tournaments must not be scheduled on canonically excluded holiday dates for the planning window.  
**Canonical owner:** `tournament_scheduler.planning.date_policy`  
**Input / fact source:** planning_problem window -> derived date exclusions  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `holiday_date_used` · finding — · score —  
**Providers:** mutation `tournament_scheduler.repair.date_policy_relocation` · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model holiday_dates_not_used`  
**Tests:** `tests/test_holiday_date_policy.py`  
**Precedence:** precedes — · depends on —

### `banned_dates_not_used`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Tournaments must not be scheduled on an operator-banned global date.  
**Canonical owner:** `tournament_scheduler.season.banned_dates`  
**Input / fact source:** decisions.json banned dates projected into the planning problem  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `banned_date_used` · finding — · score —  
**Providers:** mutation `canonical season batch`, `tournament_scheduler.repair.date_policy_relocation` · search —  
**Evidence / report:** `verify_candidate.violations`, `season banned-dates --json`  
**Tests:** `tests/test_canonical_banned_dates.py`  
**Precedence:** precedes — · depends on —

### `excluded_host_club_not_used`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A club explicitly excluded as host for a scope must not host there.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** planning_problem manual_adjustments excluded_host_clubs  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `excluded_host_club_used` · finding — · score —  
**Providers:** mutation `tournament_scheduler.repair.host_placement` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`, `rules_model excluded_host_clubs_not_used`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —

### `host_representation`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A tournament's host club must be represented by its own participating team (shared/joint registrations count for either constituent). This is the hard representation invariant; proportional hosting balance is a separate soft objective.  
**Canonical owner:** `tournament_scheduler.hosting.representation`  
**Input / fact source:** candidate host_club + tournament roster  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `host_team_missing` · finding — · score —  
**Providers:** mutation `tournament_scheduler.repair.host_team_missing`, `tournament_scheduler.repair.placement_preserving_roster` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_stage3_optimizer_host_representation.py`, `tests/test_host_team_missing_repair.py`  
**Precedence:** precedes `hosting_age_group_coverage`, `hosting_proportional_balance` · depends on —

### `locked_date_preserved`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A canonical locked date must still have a scheduled tournament.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json locked dates  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `locked_date_missing` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model locked_dates_preserved`  
**Tests:** `tests/test_canonical_baseline.py`  
**Precedence:** precedes — · depends on —

### `pinned_tournament_preserved`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A pinned tournament id must remain present in the candidate.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json pinned tournament ids  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `pinned_tournament_missing` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`, `rules_model pinned_tournaments_preserved`  
**Tests:** `tests/test_canonical_baseline.py`  
**Precedence:** precedes — · depends on —

### `canonical_locked_tournament_preserved`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** An approved/placement-locked canonical tournament must not be dropped by replanning.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json locks  
**Verifier / measurement:** `tournament_scheduler.season.baseline_overlay.verify_canonical_locks`  
**Codes:** verifier `canonical_locked_tournament_missing` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_canonical_baseline.py`  
**Precedence:** precedes — · depends on —

### `canonical_placement_preserved`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A placement-locked canonical tournament keeps its protected placement fields.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json locks  
**Verifier / measurement:** `tournament_scheduler.season.baseline_overlay.verify_canonical_locks`  
**Codes:** verifier `canonical_placement_locked` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`, `season protections`  
**Tests:** `tests/test_canonical_baseline.py`, `tests/test_approval_lifecycle.py`  
**Precedence:** precedes — · depends on —

### `canonical_participants_preserved`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A participant-locked canonical tournament keeps its protected participant list.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json locks  
**Verifier / measurement:** `tournament_scheduler.season.baseline_overlay.verify_canonical_locks`  
**Codes:** verifier `canonical_participants_locked` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`, `season protections`  
**Tests:** `tests/test_canonical_baseline.py`, `tests/test_approval_lifecycle.py`  
**Precedence:** precedes — · depends on —

### `completed_dates_closed_to_repair`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A repair must not add or move a tournament to a day before its explicit reference day.  
**Canonical owner:** `tournament_scheduler.season.completed_tournaments`  
**Input / fact source:** explicit as-of reference day of the repair command  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `completed_date_used` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.violations`  
**Tests:** `tests/test_completed_tournament_protection.py`  
**Precedence:** precedes — · depends on —

### `played_tournament_preserved`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A tournament dated before today keeps its placement, length, roster, guest places and cancellation, and no tournament is added or moved to a day already past, unless an operator records a correction with a reason.  
**Canonical owner:** `tournament_scheduler.season.completed_tournaments`  
**Input / fact source:** the stored canonical plan and the day of the write  
**Verifier / measurement:** `tournament_scheduler.application.canonical_season.played_lock`  
**Codes:** verifier `played_tournament_changed` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season move --dry-run`, `season batch --dry-run`  
**Tests:** `tests/test_played_lock.py`  
**Precedence:** precedes — · depends on —

### `accepted_change_protection`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** The protected intent of an accepted maintenance change (a team's must/must-not participation, or an accepted placement field) survives later canonical mutations until an operator explicitly releases or supersedes it. A protection guards the exact result of one accepted change; it is neither the semantic request nor a baseline approval lock.  
**Canonical owner:** `tournament_scheduler.season.change_protections`  
**Input / fact source:** decisions.json change_protections (active records)  
**Verifier / measurement:** `tournament_scheduler.season.change_protections.protection_violations`  
**Codes:** verifier `change_protection_violation` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `change_protection_report`, `decisions.json change_protections`  
**Tests:** `tests/test_season_state.py`  
**Precedence:** precedes — · depends on —

### `participation_hard_max`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** An explicitly configured participation hard maximum is a legality boundary and is operator-waivable. It is separate from the ordinary participation target, which is a soft objective and never a hard cap.  
**Canonical owner:** `tournament_scheduler.participation.targets`  
**Input / fact source:** planning_problem participation_hard_max / participation_hard_max_by_age_group  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `participation_hard_max_exceeded` · finding — · score —  
**Providers:** mutation `tournament_scheduler.participation.deviation_repair` · search —  
**Evidence / report:** `verify_candidate.violations`, `verify_candidate.waived_violations`, `waiver list`  
**Tests:** `tests/test_participation_targets.py`, `tests/test_operator_waivers.py`  
**Precedence:** precedes — · depends on —

### `game_team_membership`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Every exported game is between two declared participants of its tournament.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament roster + games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `game_team_not_participant` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `valid_game_record`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** Every exported game record is a well-formed object with distinct participants.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `invalid_game_record` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `game_round_integrity`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** Every exported game has a valid positive round number.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `invalid_game_round` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `game_integrity_ambiguous_participants`

`Hard constraint` · status `active` · operator-waivable: no (structural)  
**Priority tier:** hard (0)  
**Meaning:** A tournament's participant labels must be present and unique before game integrity can be judged.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament roster labels  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `game_integrity_ambiguous_participants` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `round_robin_pairing`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A round-robin tournament plays every required pairing exactly once.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament roster + games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `round_robin_missing_pair`, `round_robin_duplicate_pair` · finding — · score —  
**Providers:** mutation `tournament_scheduler.shape.game_generation` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `team_unique_per_round`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A team plays at most one game per round.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** candidate tournament games  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `team_double_booked_in_round` · finding — · score —  
**Providers:** mutation `tournament_scheduler.shape.game_generation` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `tournament_round_count`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A limited-rounds tournament produces exactly the effective configured round count.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** planning_problem rounds_per_tournament + effective shape  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `configured_round_count_mismatch` · finding — · score —  
**Providers:** mutation `tournament_scheduler.shape.game_generation` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `intra_club_game_minimum`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** Same-club matchups are limited to the minimum required by the limited-rounds format.  
**Canonical owner:** `tournament_scheduler.planning.verification`  
**Input / fact source:** planning_problem parallel_games + roster club labels  
**Verifier / measurement:** `tournament_scheduler.planning.verification.verify_final_candidate`  
**Codes:** verifier `avoidable_same_club_matchup` · finding — · score —  
**Providers:** mutation `tournament_scheduler.shape.game_generation` · search —  
**Evidence / report:** `verify_final_candidate.violations`  
**Tests:** `tests/test_final_verification.py`  
**Precedence:** precedes — · depends on —

### `request_team_unavailable`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A durable operator request constraint: the team must not play inside its declared unavailable date range.  
**Canonical owner:** `tournament_scheduler.season.request_constraints`  
**Input / fact source:** canonical decisions.json request constraints  
**Verifier / measurement:** `tournament_scheduler.season.request_constraints.request_constraint_violations`  
**Codes:** verifier `team_unavailable` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season constraints --json`, `canonical apply boundary refusals`  
**Tests:** `tests/test_request_constraints.py`  
**Precedence:** precedes — · depends on —

### `request_minimum_gap`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A durable operator request constraint: the team must keep at least the requested days between tournaments.  
**Canonical owner:** `tournament_scheduler.season.request_constraints`  
**Input / fact source:** canonical decisions.json request constraints  
**Verifier / measurement:** `tournament_scheduler.season.request_constraints.request_constraint_violations`  
**Codes:** verifier `minimum_gap` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season constraints --json`, `canonical apply boundary refusals`  
**Tests:** `tests/test_request_constraints.py`  
**Precedence:** precedes — · depends on —

### `request_opponent_avoidance`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A durable operator request constraint: two teams must not meet inside the declared date range.  
**Canonical owner:** `tournament_scheduler.season.request_constraints`  
**Input / fact source:** canonical decisions.json request constraints  
**Verifier / measurement:** `tournament_scheduler.season.request_constraints.request_constraint_violations`  
**Codes:** verifier `opponent_avoidance` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season constraints --json`, `canonical apply boundary refusals`  
**Tests:** `tests/test_request_constraints.py`  
**Precedence:** precedes — · depends on —

### `request_rink_closed`

`Hard constraint` · status `active` · operator-waivable: yes  
**Priority tier:** hard (0)  
**Meaning:** A durable operator request constraint: no tournament is played in the rink while it is closed.  
**Canonical owner:** `tournament_scheduler.season.request_constraints`  
**Input / fact source:** canonical decisions.json request constraints  
**Verifier / measurement:** `tournament_scheduler.season.request_constraints.request_constraint_violations`  
**Codes:** verifier `rink_closed` · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season constraints --json`, `canonical apply boundary refusals`  
**Tests:** `tests/test_rink_closure.py`  
**Precedence:** precedes — · depends on —

### `hosting_age_group_coverage`

`Operational obligation` · status `active` · operator-waivable: yes  
**Priority tier:** operational obligation (1)  
**Meaning:** For every (club, age_group) with at least one eligible team, the club receives at least one hosting responsibility in that age group during the season whenever the number of tournaments makes it mathematically possible. A durable, age-group withdrawal removes the retiring team from that eligible pool, so it no longer creates a hosting obligation no operation could satisfy. This is club x age-group coverage, not aggregate club hosting. A structural shortfall (fewer tournaments than clubs needing coverage) is surfaced explicitly, never hidden as a soft imbalance.  
**Canonical owner:** `tournament_scheduler.hosting.coverage.hosting_targets_with_coverage_floor`  
**Input / fact source:** planning_problem eligible teams (registered roster minus durable age-group withdrawals) + candidate tournaments (hosting_coverage_matrix)  
**Verifier / measurement:** `tournament_scheduler.hosting.coverage.hosting_coverage_matrix`  
**Codes:** verifier — · finding `unresolved_hosting_obligations`, `unresolved_hosting`, `unresolved_hosting_obligation` · score `hosting.unresolved_obligations_count`  
**Providers:** mutation `tournament_scheduler.hosting.balance_repair`, `tournament_scheduler.repair.host_placement`, `tournament_scheduler.repair.unplaced_placement`, `tournament_scheduler.hosting.same_age_repair`, `tournament_scheduler.hosting.cross_age_repair` · search `tournament_scheduler.repair.search_neighborhood`  
**Evidence / report:** `plan.unresolved_hosting_obligations`, `verify_candidate.unresolved_hosting_obligations`, `publication_readiness unresolved_hosting`, `rules_model hosting_obligation_coverage`  
**Tests:** `tests/test_hosting_coverage.py`, `tests/test_hosting_same_age_repair.py`  
**Precedence:** precedes `hosting_proportional_balance` · depends on `host_representation`

### `hosting_responsibility`

`Operational obligation` · status `active` · operator-waivable: yes  
**Priority tier:** operational obligation (1)  
**Meaning:** Once a hosting responsibility is assigned, calendar convenience must not silently transfer it to another club. If the responsible host has no verified automatic slot, the responsibility is preserved and the tournament becomes MANUAL PLACEMENT REQUIRED rather than moving the burden. This is a cross-path invariant over placement/repair/search.  
**Canonical owner:** `tournament_scheduler.hosting.responsibility`  
**Input / fact source:** hosting_coverage target/actual ledger + candidate physical hosting  
**Verifier / measurement:** `tournament_scheduler.hosting.responsibility.hosting_responsibility_facts`  
**Codes:** verifier — · finding `unexplained_hosting_responsibility_transfer` · score —  
**Providers:** mutation `tournament_scheduler.repair.responsibility_preserving`, `tournament_scheduler.repair.unplaced_placement` · search —  
**Evidence / report:** `hosting_responsibility finding code`, `repair/search option rejection evidence`, `review/audit evidence`  
**Tests:** `tests/test_hosting_responsibility.py`  
**Precedence:** precedes — · depends on `hosting_age_group_coverage`

### `tournament_placement_obligation`

`Operational obligation` · status `active` · operator-waivable: yes  
**Priority tier:** operational obligation (1)  
**Meaning:** A scheduled tournament's host is chosen among its participants; when no legal and trustworthy slot exists for the responsible host, the obligation stays unresolved for manual placement instead of being given to an unrelated club.  
**Canonical owner:** `tournament_scheduler.placement.normalization`  
**Input / fact source:** candidate placements + host calendar availability  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier — · finding `unplaced_placement`, `unplaced_tournament_placement`, `tournament_placement_shortfall`, `completed_tournament_placement_shortfall`, `planning_phase_placement_leftovers` · score —  
**Providers:** mutation `tournament_scheduler.repair.unplaced_placement`, `tournament_scheduler.repair.host_placement` · search —  
**Evidence / report:** `plan.unresolved_tournament_placements`, `manual work items`  
**Tests:** `tests/test_placement_normalization.py`, `tests/test_unplaced_placement_repair.py`  
**Precedence:** precedes — · depends on —

### `guest_reservation_integrity`

`Operational obligation` · status `active` · operator-waivable: yes  
**Priority tier:** operational obligation (1)  
**Meaning:** A reserved guest place is a deliberate capacity reservation that counts toward capacity/ice-time shape but never toward RVV participation, hosting, fairness or travel; participant optimization/repair cannot consume it.  
**Canonical owner:** `tournament_scheduler.shape.guest_slots`  
**Input / fact source:** canonical tournament guest_slot records  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier `guest_reservation_integrity` · finding — · score —  
**Providers:** mutation `guest-fill`, `guest-release` · search —  
**Evidence / report:** `season_plan.html guest places`, `semantic audit guest_reservations`  
**Tests:** `tests/test_guest_slots.py`  
**Precedence:** precedes — · depends on —

### `hosting_proportional_balance`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** strong goal (2)  
**Meaning:** After the age-group coverage floor is satisfied (or a structural shortfall is explicitly surfaced), remaining hosting responsibility is distributed roughly in proportion to eligible team counts. This objective is secondary to coverage: a larger club may legitimately under-host relative to its proportional target so a smaller club gets its first responsibility.  
**Canonical owner:** `tournament_scheduler.hosting.coverage.hosting_balance_matrix`  
**Input / fact source:** planning_problem eligible teams + candidate tournaments  
**Verifier / measurement:** `tournament_scheduler.hosting.coverage.material_hosting_balance_imbalances`  
**Codes:** verifier — · finding `hosting_balance_imbalances`, `hosting_balance_imbalance` · score `hosting.spread`  
**Providers:** mutation `tournament_scheduler.hosting.balance_repair` · search —  
**Evidence / report:** `score_candidate.hosting.spread`, `verify_candidate.hosting_balance_imbalances`, `rules_model hosting_deviation`  
**Tests:** `tests/test_hosting_coverage.py`  
**Precedence:** precedes — · depends on `hosting_age_group_coverage`

### `participation_target`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** strong goal (2)  
**Meaning:** The configured per-team/per-half tournament participation target is a desired optimization goal with evidenced relaxation, not an unconditional obligation or hard bound. Attainment is optimized within real season capacity; a capacity-constrained miss is not itself a planning failure.  
**Canonical owner:** `tournament_scheduler.participation.targets`  
**Input / fact source:** controlled workbook participation_targets_by_age_group / explicit team targets  
**Verifier / measurement:** `tournament_scheduler.participation.targets.evaluate_participation`  
**Codes:** verifier — · finding `participation_target_deviation`, `participation_shortfalls`, `settled_participation_shortfalls`, `completed_participation_shortfalls`, `participation_deviation` · score `participation.spread`, `participation.club_pool_unresolved_avoidable_deviation_count`, `participation.club_pool_unresolved_shortfall_count`, `participation.club_pool_unresolved_season_total_absolute_deviation`, `participation.club_pool_unresolved_max_team_season_deviation`, `participation.club_pool_unresolved_half_total_absolute_deviation`, `participation.club_pool_unresolved_max_team_half_deviation`  
**Providers:** mutation `tournament_scheduler.participation.deviation_repair` · search `tournament_scheduler.stage3.optimizer`  
**Evidence / report:** `score_candidate.participation.*`, `verify_candidate.participation_deviations`, `rules_model participation_target_deviation`, `rules_model participation_shortfalls`  
**Tests:** `tests/test_participation_targets.py`  
**Precedence:** precedes — · depends on —

### `intra_club_participation_distribution`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Within a multi-team club and age group, participation is rotated evenly across the club's sibling team labels. An aggregate-complete but label-uneven pool is a distribution imbalance, not a missing participation opportunity.  
**Canonical owner:** `tournament_scheduler.participation.targets`  
**Input / fact source:** planning_problem club pools + candidate participations  
**Verifier / measurement:** `tournament_scheduler.participation.targets`  
**Codes:** verifier — · finding `intra_club_participation_distribution` · score —  
**Providers:** mutation `tournament_scheduler.repair.intra_club_distribution` · search —  
**Evidence / report:** `verify_candidate.participation_club_pools`, `rules_model club_participation_fairness`  
**Tests:** `tests/test_participation_targets.py`, `tests/test_intra_club_distribution.py`  
**Precedence:** precedes — · depends on —

### `home_representation`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** strong goal (2)  
**Meaning:** When a multi-team club hosts a tournament, the club's sibling teams take turns representing it. A spread of 0-1 is balanced; hosting coverage/balance is unchanged by which sibling shows up.  
**Canonical owner:** `tournament_scheduler.participation.home_representation`  
**Input / fact source:** candidate host club + tournament roster  
**Verifier / measurement:** `tournament_scheduler.participation.home_representation`  
**Codes:** verifier — · finding `home_representation`, `home_representation_skew` · score `home_representation.max_material_spread`, `home_representation.material_skew_pool_count`  
**Providers:** mutation `tournament_scheduler.repair.home_representation` · search —  
**Evidence / report:** `score_candidate.home_representation.*`, `rules_model`  
**Tests:** `tests/test_home_representation.py`  
**Precedence:** precedes — · depends on —

### `opponent_repetition`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Teams should meet diverse opponents; repeated pairings beyond the configured expectation are minimized. The primary opponent identity is the opposing club within an age group, not the exact squad label, so a swap between sibling squads is not a new opponent. Exact squad-pair counts remain available as diagnostics.  
**Canonical owner:** `tournament_scheduler.scoring.quality_objectives`  
**Input / fact source:** candidate generated games  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding — · score `opponent_diversity.unique_pairs`, `opponent_diversity.pairwise_novelty`, `opponent_diversity.max_pair_repeat`, `opponent_diversity.pairs_meeting_3_plus`, `opponent_diversity.max_club_pair_repeat`, `opponent_diversity.club_pairs_meeting_3_plus`  
**Providers:** mutation — · search —  
**Evidence / report:** `score_candidate.opponent_diversity.*`, `rules_model pairwise_matchups`  
**Tests:** `tests/test_quality_objectives.py`  
**Precedence:** precedes — · depends on —

### `opponent_club_diversity`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Each individual squad should meet a variety of opposing clubs within its age group. Exposure to one club is normalized by that club's squad supply, so a large multi-squad club is not penalized merely for supplying more opponents, while genuinely concentrated exposure remains visible.  
**Canonical owner:** `tournament_scheduler.participation.opponent_diversity`  
**Input / fact source:** candidate participants and generated games  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding — · score `opponent_diversity.min_distinct_opponent_clubs`, `opponent_diversity.max_club_exposure_index`  
**Providers:** mutation — · search —  
**Evidence / report:** `score_candidate.opponent_diversity.*`  
**Tests:** `tests/test_opponent_diversity.py`  
**Precedence:** precedes — · depends on —

### `inter_club_diversity`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Tournaments should mix teams across clubs rather than concentrating same-club matchups.  
**Canonical owner:** `tournament_scheduler.scoring.quality_objectives`  
**Input / fact source:** candidate generated games  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding — · score `opponent_diversity.inter_club_diversity`, `opponent_diversity.same_club_pairing_count`, `opponent_diversity.max_same_club_teams_per_tournament`, `opponent_diversity.club_count_excess_over_2`, `opponent_diversity.tournaments_with_3plus_same_club`  
**Providers:** mutation — · search —  
**Evidence / report:** `score_candidate.opponent_diversity.inter_club_diversity`  
**Tests:** `tests/test_quality_objectives.py`  
**Precedence:** precedes — · depends on —

### `temporal_spacing`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A fixed team's tournaments, or the distributable load of an explicitly rotatable sibling pool, should be spaced sensibly; very short turnaround gaps are minimized.  
**Canonical owner:** `tournament_scheduler.participation.team_schedule_quality`  
**Input / fact source:** candidate tournament dates plus explicit rotatable participant-pool declarations  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding `temporal_clustering` · score `turnaround.min_turnaround_days`, `turnaround.gaps_under_days.7`, `turnaround.gaps_under_days.14`  
**Providers:** mutation `tournament_scheduler.repair.coupled_placement` · search —  
**Evidence / report:** `score_candidate.turnaround.*`, `rules_model`  
**Tests:** `tests/test_team_schedule_quality.py`, `tests/test_fairness_temporal.py`  
**Precedence:** precedes — · depends on —

### `rotatable_participant_pool`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Only explicitly declared club + age-group sibling pools may distribute participant opportunities across labels; unavoidable congestion, deprivation, and extreme label imbalance remain regressions.  
**Canonical owner:** `tournament_scheduler.participation.participant_pool_consequences`  
**Input / fact source:** controlled workbook Deltakerpooler sheet and candidate tournament rosters  
**Verifier / measurement:** `tournament_scheduler.participation.team_schedule_quality`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `team_consequences.*.team_level`, `team_consequences.*.participant_pool`, `season_findings.temporal_clustering`  
**Tests:** `tests/test_team_schedule_quality.py`, `tests/test_season_state.py`  
**Precedence:** precedes — · depends on —

### `temporal_coverage`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A team's tournaments should cover the season rather than cluster in one stretch.  
**Canonical owner:** `tournament_scheduler.participation.temporal_coverage`  
**Input / fact source:** candidate tournament dates per team  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding — · score `temporal.max_gap_days`, `temporal.offenders_count`  
**Providers:** mutation — · search —  
**Evidence / report:** `score_candidate.temporal.*`  
**Tests:** `tests/test_temporal_coverage.py`  
**Precedence:** precedes — · depends on —

### `travel_distance`

`Soft objective` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Estimated team travel between home and away arenas should be kept reasonable.  
**Canonical owner:** `tournament_scheduler.clubs.distances`  
**Input / fact source:** configured club distances + candidate placements  
**Verifier / measurement:** `tournament_scheduler.planning.contract.score_candidate`  
**Codes:** verifier — · finding — · score `travel`  
**Providers:** mutation — · search —  
**Evidence / report:** `score_candidate travel evidence`, `rules_model travel detail rows`  
**Tests:** `tests/test_club_distances.py`  
**Precedence:** precedes — · depends on —

### `shared_host_choice`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A joint registration such as Kongsberg/Tønsberg can genuinely require a contextual choice of which constituent physically carries the shared hosting responsibility. This is the limited case where agent/operator judgment over deterministic registration facts is legitimate.  
**Canonical owner:** `tournament_scheduler.hosting.shared_decision`  
**Input / fact source:** joint-registration club labels + hosting_responsibility facts  
**Verifier / measurement:** `tournament_scheduler.hosting.coverage.shared_registration_facts`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `shared host decision action` · search —  
**Evidence / report:** `plan.shared_host_decisions`, `rules_model shared_host_* decisions`  
**Tests:** `tests/test_shared_host_decision.py`  
**Precedence:** precedes — · depends on `hosting_age_group_coverage`, `hosting_responsibility`

### `operator_waiver`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** An authorized operator may explicitly waive a classified hard planning rule for a precise scope. The planner/agent may suggest but never create or broaden a waiver; waived violations stay visible and downgrade publication readiness.  
**Canonical owner:** `tournament_scheduler.season.waivers`  
**Input / fact source:** canonical operator waiver records  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier — · finding `operator_waivers` · score —  
**Providers:** mutation `waiver create/revoke` · search —  
**Evidence / report:** `verify_candidate.waived_violations`, `publication_readiness operator_waivers`  
**Tests:** `tests/test_operator_waivers.py`  
**Precedence:** precedes — · depends on —

### `operator_accepted_participation_deviation`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** An operator may deliberately live with a bounded participation deviation. The acceptance never changes the target or the schedule, is bound to the deviation scope/magnitude and becomes stale when the target changes or the deviation worsens.  
**Canonical owner:** `tournament_scheduler.participation.targets`  
**Input / fact source:** canonical decisions.json operator acceptances  
**Verifier / measurement:** `tournament_scheduler.participation.targets.evidence_covers_deviation`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season findings`, `participation avoidability classification`  
**Tests:** `tests/test_participation_targets.py`, `tests/test_season_maintenance.py`  
**Precedence:** precedes — · depends on —

### `canonical_move_preconditions`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A canonical move requires a known, active tournament and a valid placement inside the planning window. Crossing the planning half requires explicit operator permission. Read-only diagnostic collection cannot grant that permission.  
**Canonical owner:** `tournament_scheduler.application.canonical_season.move_construction`  
**Input / fact source:** canonical tournament + requested placement + explicit move permissions  
**Verifier / measurement:** —  
**Codes:** verifier — · finding `crosses_planning_half`, `move_precondition` · score —  
**Providers:** mutation `season move`, `season batch` · search —  
**Evidence / report:** `season move --dry-run`, `season slot-candidates`  
**Tests:** `tests/test_slot_candidates.py`, `tests/test_canonical_batch_maintenance.py`  
**Precedence:** precedes — · depends on —

### `manual_placement_opt_in`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** An automatic canonical mutation may not newly introduce a fixed-busy, manual/untrusted-calendar or host-confirmation placement. Only an operator exception for that exact placement, naming the overridden rules, reason and source, authorizes it; it is never inherited by another placement and is not a booking confirmation.  
**Canonical owner:** `tournament_scheduler.season.acceptability`  
**Input / fact source:** current canonical baseline + candidate placements + recorded or supplied placement exceptions  
**Verifier / measurement:** `tournament_scheduler.season.acceptability`  
**Codes:** verifier — · finding `manual_placement` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `operational_acceptable / required_placement_exceptions`, `season audit-placements`  
**Tests:** `tests/test_operational_acceptability.py`, `tests/test_placement_exceptions.py`  
**Precedence:** precedes — · depends on —

### `guest_slot_reservation`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** The operator reserves guest places as intent; the selection among legal alternatives is recorded as a decision.  
**Canonical owner:** `tournament_scheduler.shape.guest_slots`  
**Input / fact source:** operator guest intent + season guest-candidates  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `guest-reserve`, `guest-fill`, `guest-release` · search —  
**Evidence / report:** `season guest-report`, `season_plan.html`  
**Tests:** `tests/test_guest_slots.py`  
**Precedence:** precedes — · depends on —

### `season_quality_baseline`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** An operator may accept the current set and severity of non-hard findings as the season's regression reference. The baseline records stable finding ids and measurements (never aggregate counts alone), so later maintenance classifies fresh findings as known/improved/resolved/regressed/new. It never suppresses hard verification failures and never changes the schedule.  
**Canonical owner:** `tournament_scheduler.season.accepted_baseline`  
**Input / fact source:** canonical decisions.json season baseline + fresh season findings  
**Verifier / measurement:** `tournament_scheduler.planning.contract.verify_candidate`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `season baseline create`, `season baseline advance`, `season baseline replace` · search —  
**Evidence / report:** `season findings baseline comparison`, `season/<season>/decisions.json season_baseline`, `export/evidence_bundle.json season_baseline`  
**Tests:** `tests/test_season_baseline.py`  
**Precedence:** precedes — · depends on —

### `operator_banned_date`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** The operator may ban a global date as unusable for every tournament; the ban is durable policy, not a one-off.  
**Canonical owner:** `tournament_scheduler.season.banned_dates`  
**Input / fact source:** canonical decisions.json banned dates  
**Verifier / measurement:** —  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `season ban-date`, `season unban-date` · search —  
**Evidence / report:** `season banned-dates --json`  
**Tests:** `tests/test_canonical_banned_dates.py`  
**Precedence:** precedes — · depends on —

### `operator_holiday_date_exception`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** The operator may allow one date that is excluded only by the derived holiday/date policy; the exception does not override explicit banned dates.  
**Canonical owner:** `tournament_scheduler.season.holiday_exceptions`  
**Input / fact source:** canonical decisions.json holiday_date_exceptions  
**Verifier / measurement:** —  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `season allow-holiday-date`, `season disallow-holiday-date` · search —  
**Evidence / report:** `season holiday-date-exceptions --json`  
**Tests:** `tests/test_holiday_date_policy.py`  
**Precedence:** precedes — · depends on —

### `operator_ice_time_override`

`Operator decision` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** The operator may bind a host-confirmed per-tournament occupied duration that differs from the age-group default. Direct manual overrides are explicit, revision-bound and may not go below the actual-round format minimum or governing booking floor. An accepted authoritative calendar association may also bind the source event's exact interval first and surface any format/governing feasibility concern separately.  
**Canonical owner:** `tournament_scheduler.season.ice_time_overrides`  
**Input / fact source:** canonical decisions.json ice_time_minutes_overrides  
**Verifier / measurement:** —  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation `season set-ice-time-minutes`, `season clear-ice-time-minutes` · search —  
**Evidence / report:** `season ice-time-overrides --json`  
**Tests:** `tests/test_ice_time_overrides.py`  
**Precedence:** precedes — · depends on —

### `calendar_source_trust`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A per-club calendar is only trustworthy when the configured source produced usable evidence this run. A 'known' status does not prove every candidate time is free; an untrusted calendar, or a day that a trusted calendar was not completely read for, yields manual placement, never a silent pass.  
**Canonical owner:** `tournament_scheduler.pipeline.source_health`  
**Input / fact source:** Stage 2 source/calendar evidence + cache provenance  
**Verifier / measurement:** `tournament_scheduler.booking.calendar_date_support`  
**Codes:** verifier — · finding `manual_calendar_placements` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `club_calendar_status`, `manual_calendar_placements`, `rules_model calendar_trust_by_host`  
**Tests:** `tests/test_source_health.py`, `tests/test_calendar_availability.py`  
**Precedence:** precedes — · depends on —

### `club_venue_profile`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Durable club-specific venue resource footprints and internal-allocation availability are validated, evidence-backed repository profiles shared by planning, conflict checking and booking reconciliation; a club without a profile keeps generic behavior.  
**Canonical owner:** `tournament_scheduler.clubs.profiles`  
**Input / fact source:** tournament_scheduler/club_profiles/*.json  
**Verifier / measurement:** `tournament_scheduler.booking.ice_resources / tournament_scheduler.booking.calendar_availability`  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `booking assessment resource_coverage`, `verify_candidate.club_controlled_available_allocations_used`  
**Tests:** `tests/test_club_profiles.py`, `tests/test_ice_resource_assessment.py`, `tests/test_sandefjord_allocation.py`  
**Precedence:** precedes — · depends on —

### `calendar_interval_classification`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A host's calendar interval is classified fixed_busy (hard external conflict), movable_busy (host-controlled, requires host confirmation), club_controlled_available (profile-authorized internal allocation, not scraper-proven free), or unclassified. The classification is policy evidence, not a scheduling rule in itself. A promoted season may also carry an explicit event-to-tournament booking association overlay that makes one fixed event non-conflicting only for the associated tournament while that event still covers the tournament's current canonical occupied interval.  
**Canonical owner:** `tournament_scheduler.booking.calendar_availability / tournament_scheduler.booking.calendar_bookings`  
**Input / fact source:** configured club profiles + stage-2 calendar intervals + decisions.json calendar_booking_associations  
**Verifier / measurement:** `tournament_scheduler.planning.contract.external_calendar_conflict`  
**Codes:** verifier — · finding `external_calendar_conflicts`, `manual_external_conflict_placements`, `movable_host_confirmation_required`, `movable_capacity_opportunity`, `duplicate_calendar_booking_association`, `stale_calendar_booking_association` · score —  
**Providers:** mutation `tournament_scheduler.repair.movable_capacity`, `tournament_scheduler.application.canonical_season.calendars.associations.confirm_calendar_booking` · search —  
**Evidence / report:** `movable_allocations_used`, `club_controlled_available_allocations_used`, `manual_external_conflict_placements`, `calendar_booking_associations`  
**Tests:** `tests/test_calendar_availability.py`, `tests/test_movable_capacity_repair.py`, `tests/test_approval_lifecycle.py`  
**Precedence:** precedes — · depends on —

### `club_pool_classification`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** For each club x age group x scope, the registered teams' aggregate target/actual is classified as complete / intra_club_distribution / minor|material_club_pool_shortfall / single_team_deviation / over_target. The classification is the single source of truth for whether a residual is a genuine player-pool shortage.  
**Canonical owner:** `tournament_scheduler.participation.targets`  
**Input / fact source:** planning_problem club pools + candidate participations  
**Verifier / measurement:** —  
**Codes:** verifier — · finding — · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.participation_club_pools`, `rules_model club_participation_fairness`  
**Tests:** `tests/test_participation_targets.py`  
**Precedence:** precedes — · depends on —

### `search_coverage_evidence`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** A bounded repair/search result records what was actually tried: option_available, search_incomplete, bounded_search_exhausted, proven_infeasible or inapplicable, bound to a search capability/version. Zero options means only that this search found none, never proof of global infeasibility.  
**Canonical owner:** `tournament_scheduler.repair.capability`  
**Input / fact source:** repair/search provider run results  
**Verifier / measurement:** —  
**Codes:** verifier — · finding `bounded_search_exhausted`, `proven_infeasible`, `search_incomplete` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `season findings search_coverage`, `stage3 converge coverage`  
**Tests:** `tests/test_search_neighborhood_repair.py`  
**Precedence:** precedes — · depends on —

### `approval_lifecycle`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Operator approvals/locks live in decisions.json separately from schedule facts. A changed placement fingerprint becomes a stale approval whose lock is dropped; a participant-locked approval also stales when its roster/game structure changes. An approval whose tournament is gone becomes orphaned. Both require re-review.  
**Canonical owner:** `tournament_scheduler.season.baseline_overlay`  
**Input / fact source:** canonical decisions.json approvals  
**Verifier / measurement:** —  
**Codes:** verifier `stale_approval`, `orphaned_approval` · finding `stale_approvals`, `orphaned_approvals` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.stale_approvals`, `verify_candidate.orphaned_approvals`  
**Tests:** `tests/test_approval_lifecycle.py`, `tests/test_canonical_baseline.py`  
**Precedence:** precedes — · depends on —

### `verification_completeness`

`Fact / evidence semantic` · status `active` · operator-waivable: yes  
**Priority tier:** soft (3)  
**Meaning:** Verification reports which checks were skipped because their required input was unavailable. An incomplete verification is never a pass.  
**Canonical owner:** `tournament_scheduler.planning.contract`  
**Input / fact source:** available planning problem fields  
**Verifier / measurement:** —  
**Codes:** verifier — · finding `incomplete_verification` · score —  
**Providers:** mutation — · search —  
**Evidence / report:** `verify_candidate.skipped`, `publication_readiness incomplete_verification`  
**Tests:** `tests/test_planning_contract.py`  
**Precedence:** precedes — · depends on —
