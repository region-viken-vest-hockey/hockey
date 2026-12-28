# System architecture

This document describes the current high-level RVV Miniputt system. Detailed workbook fields belong in `rvv-miniputt-input-formats.md`; detailed operation belongs in `rvv-miniputt-pipeline.md`.

## System shape

RVV Miniputt is a repository-operated Python system, not a continuously hosted application.

It has three related workflows:

1. **Season planning and canonical-season maintenance** — registrations/configuration + calendar evidence → verified schedule → promoted operational state → review/export bundle.
2. **Påmeldte lag** — reviewed registration export → public registered-team snapshot.
3. **Aktivitetskalender** — regional activity workbook → public activity-calendar snapshot.

All three may feed the same sanitized GitHub Pages publication snapshot.

## Visual architecture and decision model

The focused [planning and decision architecture](architecture/planning-model.md) contains three maintained Mermaid views: system/data flow, planner-independent hard/obligation/soft semantics with CP-SAT and Pareto/Stage 3 ownership, and the planning → promotion → canonical maintenance → publication lifecycle. Use its [concept/owner routing table](architecture/planning-model.md#concept-and-owner-routing) as a starting map, then follow the [generated rule catalog](architecture/rule-catalog.md) and executable verifier/owner rather than treating a diagram as rule code. [Architecture regeneration guidance](architecture/README.md) instructs Archify to preserve this semantic view instead of replacing it with an imports-only graph.

**Authority boundary:** Stage 3 builds, measures and adopts candidates; Stage 4 creates the exact-candidate review/audit handoff; deliberate promotion makes Git-backed season state authoritative. After publication the sealed season is maintained through scoped verified canonical mutations, not implicitly replanned using today's inputs or optimizer.

## Booking reconciliation versus planning (target contract)

[ADR 0005](adr/0005-reconciliation-is-not-planning.md) governs the implementation target in #504. Planning proposes candidate placements and applies planning minima; reconciliation records exact authoritative existing-booking evidence and checks the operational consequences of the exact proposed change without planner search or repair. A source fact may be retained when its proposed canonical placement fails hard team/date/arena/playing checks; rejection must not approve, lock or mutate the active placement. A short real booking is not extended to satisfy a planning floor. Booking evidence alone does not grant publication authority.

The effective canonical state must have one revision-bound projection owner for schedule, decisions and overlays. Findings, audit, export, publication preflight and seal must consume equivalent effective facts, rather than rebuilding partial overlays. This is a target architecture, not a claim that the current implementation already satisfies it.

## Sources of truth

- **The registered-team list** has one recorded owner: the reviewed **SharePoint List** (RVV), or a CSV file imported with `registrations import`. `intake/registration_source.py` owns that contract.
- **Root `input.xlsx`** is the canonical controlled input to initial season planning. A region without the workbook uses one directory of CSV files.
- **`Årshjul for aktiviteter.xlsx`** is the activity-calendar source workbook.
- **External calendar sources** are authoritative for their own availability evidence, subject to source-health/provenance checks.
- **Repository code and tests** define deterministic parsing, hard constraints, verification, metrics, persistence, export and publication safety.
- **`season/<season>/schedule.json`, `season/<season>/decisions.json` and (when present) `season/<season>/export_context.json`** are the Git-backed canonical current season state after deliberate promotion. The schedule file owns schedule facts and provenance, including refreshable calendar-evidence fingerprints in the verification context; the decisions file owns approval/lock workflow state and export/audit staleness; `export_context.json` owns the immutable public/source presentation snapshot (scrape counts, calendar viewer payload, registered-team and activity snapshots) promoted with the reviewed Stage 4 handoff. Verification stays bound to the promoted verification problem, while canonical export rebuilds source/public companion pages and the navbar source/event status from this frozen snapshot instead of mutable `.pipeline` scrape state. The same logical season may instead use the partitioned layout: a `season.json` manifest, `schedule.json` and `decisions/{operations,history,booking_evidence,protections}.json`. It is one aggregate with one canonical revision and per-partition hashes, created only by `migrate_season_to_partitioned`; mutations keep the season's layout. Callers read and write through `CanonicalSeasonStore` and never assemble partition files.
- **`.agents/skills/rvv/SKILL.md`** and `.agents/commands/rvv-miniputt/` are the shared harness-neutral operating policy/procedures.
- **GitHub issues** are the implementation backlog; ADRs preserve durable rationale.

Generated HTML, CSV, Excel, iCal, caches, checkpoints and Pages bundles are derived data. After promotion, GitHub Pages remains the official published view, while the canonical season state in Git is the machine-readable operational truth.

## Runtime state and storage

```text
controlled inputs
      ↓
shared harness instructions
      ↓
scripts/rvv-miniputt / Python CLI
      ↓
.pipeline/        transient checkpoints/cache/logs
season/<season>/  canonical schedule + decisions
export/<time>/    generated review/export bundle
      ↓
public-bundle preparation + privacy gate
      ↓
gh-pages branch   published static snapshots
```

No database, queue, long-running web service or object store is required for normal operation.

## Decision ownership

### Deterministic repository code owns

- workbook/config parsing and normalization;
- team, club, source, arena and calendar facts;
- hard scheduling constraints and candidate validation;
- reproducible metrics and scorecards;
- solver/search mechanics;
- checkpoints, manifests, fingerprints and provenance;
- canonical schedule/decision persistence;
- action validation/application;
- export, privacy and publication safety gates, including independent XLSX/HTML artifact-parity and canonical-freshness verification (`tournament_scheduler/pipeline/export_parity/`, `export-parity` CLI, `export_parity.json`, publish preflight) that compares the actual generated bytes by stable tournament id.

### Active agent owns contextual soft judgment

- which warning/quality dimension to address first;
- which exposed recovery/search/refinement action to request;
- soft trade-offs when no hard rule decides the result;
- focused recommendations and escalation;
- semantic safety-net review using bounded repository evidence.

The agent acts through validated repository capabilities/decision contracts. It cannot override a hard violation through prose.

### Human operator owns

- credentials/MFA;
- explicit policy changes/exceptions requiring authority;
- acceptance/promotion of the operational baseline;
- public publication/rollback approval;
- questions deliberately escalated by the system.

### Interactive Stage 3 is one persisted session

Interactive Stage 3 is a resumable workflow -- build a candidate, pause for a decision, persist, resume in a new process, repair/search/adopt, finalize, continue to Stage 4 -- not a one-shot batch stage. It is represented by one typed, versioned application object, `Stage3Session`, persisted through `Stage3SessionStore`, instead of being inferred by reconciling several ad-hoc side files.

```text
Stage3Session (one authoritative object per run_id)
  status, candidate_revision, candidate_fingerprint, candidate_source
  adopted baseline candidate (what keep_baseline restores)
  run-scoped decisions + candidate-scoped pending decision
  transition history + search/attempt metadata
  finalized revision/fingerprint
```

Every candidate-changing action is an explicit transition applied by `Stage3Controller`:

```text
create_baseline / assign_shared_host / resolve_placement_conflict
apply_repair / run_search / select_candidate / keep_baseline
request_operator / finalize_stage3
```

Each transition validates the submitted action against the session's exact pending scope (run-scoped decisions stay valid across later revisions where their facts remain valid; candidate-scoped decisions are revision/fingerprint-bound), invokes a deterministic domain capability, records `revision N -> N+1` (or rejects a stale action before recording provenance), and returns the next decision context or terminal result. The CLI/harness adapter parses actions and renders contexts; it does not own fall-through lifecycle semantics.

A freshly produced candidate is bound as the session's current candidate (`Stage3SessionStore.bind_candidate`) **before** any candidate-scoped decision for it is emitted. The pending decision's revision/fingerprint therefore identify the exact candidate a capability will mutate, and the hosting-responsibility guard compares that candidate to the mutation (`B -> B'`) rather than a previous attempt's adopted baseline (`A -> B'`). Binding retains the candidate it replaces as the session's baseline, so `keep_baseline` still restores the best/adopted plan while arena/repair decisions operate on the current attempt.

No-action resume (`run --interactive --resume-from 3` with no `--decision-action`) renders the session's one `pending_decision` context and exits paused. It does not enumerate capability types; an ordinary attempt-comparison decision resumes exactly like a shared-host or arena decision, and repeated resume returns the same persisted context without invoking the planner, advancing a revision or creating a new attempt.

The session also owns resume ownership: `Stage3Session.pending_resume_stage()` (exposed as `pending_decision.resume_from` by `stage3 session`) reports the stage number a transport must answer the pending decision with -- `3` for in-Stage-3 sub-decisions (`shared_host_assignment`, `arena_conflict_resolution`) and `4` for post-plan candidate adoption/repair/search decisions. The CLI rejects an action submitted with the wrong `--resume-from` with a precise lifecycle error before building any stage context or invoking a domain capability.

A candidate-scoped `request_operator` persists an explicit awaiting-operator pause carrying the question/rationale and the exact current revision/fingerprint. It never selects or finalizes a candidate, and the operator answer continues from that same revision. A hard-valid current attempt therefore stays adoptable through `select_candidate`; when a local/manual repair context is pending and `keep_baseline` would restore the previous attempt, the context also exposes `apply_candidate` for the exact current attempt.

Within one session the loop also retains a bounded portfolio of independently verified attempts (`candidate_attempts`) with stable `candidate_ref`s, so a later, worse attempt never makes an earlier good attempt unselectable. Each record carries the candidate body, revision/fingerprint, source/search arguments, hard-verification result, shared quality/objective vector, hosting/manual-placement counts, concise A/B evidence and the Stage 1/2 facts identity it was verified against. The `DecisionContext` exposes the retained refs (`facts.retained_candidates` and the `apply_candidate` enum). Adoption is still the explicit `select_candidate` transition: `InteractiveStage3Capabilities` resolves the ref from the portfolio and re-validates the retained attempt against the current Stage 1/2 facts identity and the current hard verifier (locks/decisions included), rejecting it as stale instead of trusting its original verification. The bounded retention window lives in the session, not in a side file.

The deterministic domain operations behind those transitions live in one adapter, `cli/pipeline_orchestrator/stage3_capabilities.InteractiveStage3Capabilities` (shared-host recording, arena-conflict application and next-collision enumeration, local repair application, candidate selection, baseline retention). `run_command_interactive.py` only picks the persisted session, submits the typed action to `Stage3Controller` with that adapter, and renders the returned context/exit code; it no longer contains the repair/arena/shared-host transition bodies or the fall-through branches that used to decide whether an answer replans, repairs or advances. Executing a search is still a Stage 3 entry point (it builds a new candidate and then binds the resulting revision), so the CLI maps the `run_search` transition to that entry point rather than duplicating the optimizer.

`rvv-miniputt stage3 session` exposes one compact, machine-readable view (run/session id, status, revision/fingerprint, pending decision with its resume owner, resolved decisions, finalized revision, legal next transitions) so a resume problem does not require reconciling several JSON files.

A finalized but unpromoted candidate can be refined in place without promotion, a Stage 3 reset or a Stage 1/2 rerun. `rvv-miniputt stage3 refine` reopens the exact reviewed candidate through the explicit `refine_candidate` transition (the reviewed candidate becomes the retained baseline), enumerates finding-directed repair options with the same repository-owned providers and verifier every other boundary uses, applies one verified option as a new candidate revision, re-finalizes and re-runs Stage 4. Stage 1/2 checkpoints and fingerprints are read-only inputs -- refinement never rescrapes or rebuilds the planning baseline. The replacement export's lifecycle manifest records the reviewed export it `supersedes`; the superseded export itself is marked `superseded`, kept as immutable history, protected from draft retention and refused when it is the published public projection (that transition belongs to the publication/rollback boundary). Semantic audit is not re-run inside the command: the repository owns audit-context assembly and the verdict belongs to the active harness, so the result reports `audit_required` and the fresh export fingerprint for that re-audit.

A `REVIEW_REQUIRED` result is refinement feedback rather than an automatic human escalation. `rvv-miniputt stage3 converge` composes the same single-step refinement boundary into a bounded outer loop: one controller epoch addresses an actionable finding direction, measures the provider's options on the shared objective vector, folds each independently verified non-dominated candidate into a bounded frontier and commits one accepted mutation as an internal verified revision. Internal epochs do not materialize review bundles: exactly one timestamped Stage 4 export is produced at the batch/audit boundary, and only that handoff marks `audit_required` (an unmaterialized owed handoff reports `export_required` and keeps the prior audit valid). The repository-owned pieces of that loop are split deliberately: `application.pareto_convergence` owns the dominance-pruned archive, the exploration order, the plateau counter and the terminal vocabulary; `application.convergence_refinement` only composes those mechanics with the existing providers/verifier/refinement boundary; `stage3_converge_command` is transport. No hockey legality, mutation, metric or audit judge is re-implemented in the controller. The bounded frontier and the epoch/explored-direction/remaining-finding/terminal state live on `Stage3Session` (`pareto_archive`/`convergence`, schema 6), and the owed-review-handoff flag (`export_pending`, schema 8) lives there too, so they resume with the revision/fingerprint they describe rather than in a parallel side file, and retained frontier candidate bodies stay in the existing verified-attempt portfolio. `search_incomplete` keeps exploration open; convergence stops only on `pass`, `operator_required`, `bounded_search_exhausted` or a bounded plateau/budget, and the terminal report is explicitly relative to the explored neighborhoods and configured budgets (`globally_optimal: false`). Every finding family carries the same per-finding `search_coverage`, so a bounded search that actually ran and found nothing is recorded as `bounded_search_exhausted` for that candidate (cleared on a new candidate revision) rather than staying `search_incomplete` until the epoch budget expires. Each coverage record also carries the search capability/version/fingerprint that produced it: a `bounded_search_exhausted` recorded under a superseded capability (a widened cap, a new dimension) is stale evidence, so the finding becomes retryable under the current search instead of being suppressed. The convergence report ranks the retained frontier by material audit priority (unresolved placements first) as `review_frontier`, exposes `recommended_review_candidate_ref` and records the chosen `review_selection`, so the review handoff is an explicit frontier comparison rather than the last mutation; `stage3 converge --review-candidate <ref>` adopts a specific retained candidate deliberately. `application.audit_convergence` bridges the harness-owned semantic audit into the loop: it classifies material checklist findings against the repository's current directions, marks mapped+actionable ones covered, and turns open-ended/no-capability findings into explicit operator questions instead of a blind search. The `operator audit-submit`/`audit-run` transports enter this loop automatically on `REVIEW_REQUIRED` (`--no-refine` opts out; headless rounds are bounded). Any retained non-dominated frontier candidate stays selectable through `stage3 adopt --candidate-ref <ref>` (`application.convergence_refinement.select_frontier_candidate`), which re-validates facts identity + hard verification and re-exports as a new revision; the archive entry keeps named consequence metrics (manual/unresolved counts, participation/hosting deltas, change cost, quality comparison) in addition to the objective vector.

A plain full-pipeline run must not silently invalidate that reviewed handoff. `reviewed_unpromoted_candidate` is the repository-owned lifecycle predicate (finalized session + current, non-superseded Stage 4 export + no matching `promoted_from` provenance in canonical season state); the CLI transport refuses a Stage 1 restarting run before the session is cleared and names both `stage3 refine` and the explicit `run --new-full-run` opt-in. Promotion clears the predicate.

During the migration away from the older side files, the store migrates them on first load and keeps writing them only as non-authoritative compatibility mirrors. The session -- not the mirrors -- is the read/write authority: the CLI's interactive-state helpers are a thin facade over `Stage3SessionStore`, run-scoped shared-host/fixes and candidate-scoped arena/fixes are held in separate session buckets, and the store removes every mirror on finalization. New Stage 3 capabilities must not add a feature-specific `*_state.json` authority; architecture tests block a new authoritative side-state file and block any module outside the store/facade from naming the legacy files.

## Domain package layout

Domain code is grouped by reason to change under `tournament_scheduler/<domain>/`
(issue #650). Use the package to find a concept; use the layer rules below to decide
what may import what. Flat `tournament_scheduler/*.py` modules are legacy and are
moved one domain slice at a time.

| Package | Owns | Status |
|---|---|---|
| `planning/` | planning contract (candidate extraction, planning problem, independent hard verifier and scorer) and its distribution blocks, the before/after-Christmas split, final export verification, the Stage 1/2 `season_planner` (the configured planner; its docstring maps the focused module behind each build step), participant selection and roster sizing, planner warnings, start date, derived plan state and the canonical date-admissibility policy | moved |
| `shape/` | tournament shape: hall occupancy contract, roster-shape feasibility, guest slots, round-robin and limited-round game generation, tournament identity | moved |
| `placement/` | placed/provisional/unplaced normalization, unresolved placement findings and their identity, durable placement infeasibility proofs, same-date participant relocation, the question and solver model for extra tournaments | moved |
| `hosting/` | hosting coverage, responsibility, representation, host assignment and candidate ranking, shared/joint-club hosting decisions, hosting repair providers | moved |
| `participation/` | participation targets, withdrawals and deviation repair, fairness model/scoring, temporal coverage, home representation, club opponent diversity, per-team schedule quality | moved |
| `booking/` | calendar availability and bookings, arena conflict detection and the arena-conflict decision record, candidate weekends, fixed club ice allocations (Sandefjord) | moved |
| `clubs/` + `club_profiles/` | Club reference data: the club registry (home arenas, calendar sources), which `RVV_CLUBS_FILE` can replace with the clubs of another region, validated evidence-backed venue/resource and availability profiles, and approximate driving distances | moved |
| `intake/` | season input intake: SharePoint registration import and roster configuration loading | moved |
| `stage3/` | Stage 3 search: local optimizer (`optimizer` is the stable entry point; its docstring maps the focused modules behind it), CP-SAT engine and its slot/club-cap/diagnostic helpers, the solver-neutral maintenance problem (`maintenance_problem`) and its bounded CP-SAT search (`cpsat_maintenance`, [ADR 0008](adr/0008-season-maintenance-ownership-split.md)), engine dispatch, A/B and shadow comparison, decision context | moved |
| `season/` | canonical season state and lifecycle records, promoted-season maintenance with its accepted baseline and context, maintenance findings and their resolution, operational acceptability, approvals, requests, protections and waivers | moved |
| `repair/` | repair providers (bounded, verified options per finding family) and the dispatch, evaluation, adoption and capability boundary that applies them | moved |
| `rules/` | the canonical rule catalog (`catalog`), the rules model, operational obligations and the rules report | moved |
| `scoring/` | shared quality objective vector (`quality_objectives`), the single Pareto dominance relation and bounded down-select (`pareto`), plan metric helpers (`game_metrics`) | moved |
| `publication/` | sealed-season publication identity and published baseline, reconciliation with canonical mutations, export projection guard, tournament-scoped republish eligibility, publication evidence and export lifecycle manifests | moved |
| `models.py`, `interfaces.py`, `scheduler.py` | shared tournament data model, abstract component interfaces and the scheduler orchestrator | kept at root deliberately (shared kernel and orchestration) |
| `application/` | canonical use-case orchestration and typed capabilities | layer (application) |
| `cli/`, `pipeline/`, `html/`, `excel/`, `csv/`, `ical/`, `data_sources/`, `infrastructure/` | CLI transport, pipeline orchestration, rendering/export adapters, calendar scraping, persistence | layer adapters |

Layer rules for domain packages: they must not import from `tournament_scheduler.cli` or `tournament_scheduler.infrastructure`. Each domain package has a locality guard `tests/test_<package>_package_layout.py` that pins its module set, keeps the flat modules from reappearing at the package root, and blocks imports of the CLI and infrastructure layers.


### Booking capability owners

`booking/calendar_bookings.py` is a compatibility import facade, not an implementation
owner. Existing application, verifier and export callers keep that interface.
Implementation modules import their focused dependencies directly, never back
through the facade.

| Responsibility | Implementation under `booking/` |
|---|---|
| Persisted keys and status vocabulary | `booking_vocabulary` |
| Calendar event reading, fingerprints and evidence usability | `calendar_evidence`, existing `interval_facts` |
| Tournament booking identity | `booking_facts` |
| Calendar association records, validity and findings | `calendar_associations` |
| Stored verdicts on whether a calendar event is a planned tournament, the open cases and the facts each verdict rests on; used through `season judge-calendar-events` | `calendar_event_verdicts` |
| The calendar's own event id, and which event an accepted booking became after the club edited it | `calendar_source_ids` |
| Manual assertion records and validity; source-stated interval parsing | `manual_assertions`, `stated_intervals` |
| Club document identity/version and source records | `club_booking_sources` |
| Cancellation authority release | `booking_cancellation` |
| Exact accepted interval classification; authority projection and floor findings | `accepted_interval_evidence`, `booking_authority_projection` |
| Observation records, freshness and effective calendar status | `calendar_observations` |
| Advisory per-source scrape age (not booking validity) | `evidence_freshness` |
| Rejected source evidence retention and unresolved records | `rejected_booking_evidence` |
| One booking-status row; aggregate status/history | `booking_status_row`, `booking_status_report` |
| Manual work queue; club-source interpretation/overlap report | `manual_booking_queue`, `club_source_projection` |
| Read-only tournament/event crosswalk composition | `booking_assessment` |
| Assessment source coverage, tournament classification and reverse event view | `assessment_sources`, `assessment_tournament`, `assessment_events` |
| Calendar-to-plan completeness dispositions over the crosswalk; accepted event ownership; event relevance | `calendar_completeness`, `calendar_event_ownership`, `tournament_event_signals` |
| Season and calendars compared in both directions, consumed by `season calendar-agreement` and the publish gate (`pipeline/publish_calendar_gate.py`) | `calendar_agreement` |

The read models compose evidence/authority facts without persisting decisions or
changing placements. Source coverage is not event identity; accepted evidence is
not publication authority. The application/store still owns revision binding and
atomic persistence. Projection characterization, canonical application integration
and booking-package dependency tests guard these boundaries. The canonical application
`canonical_season/calendars/status.py` adds revision-bound per-source provenance and
attention explanations to the shared booking report consumed by inspection and the
CLI; `pipeline/source_health_scope.py` owns configured-source inventory for pipeline
health, independently of canonical evidence.

Recorded exceptions: `publication/` still reaches outward for a few existing dependencies, tracked for follow-up rather than enforced by the locality guard: `pipeline/fingerprints` (stable payload hashing), `html` (the cancelled-tournaments filename constant), `hosting` and `season` helpers, and, lazily, `application/canonical_season/store_facade` (booking status and decision loads in `scope`). The publication-lifecycle orchestration that imports the canonical season store stays in `pipeline/publication_lifecycle`.

## Scheduling-rule implementation map

Scheduling rules must have one authoritative implementation and remain valid across initial generation, optimization, repair, promoted-season maintenance and export. Do not fix a persistent invariant only in whichever planner path first exposed the bug.

| Concern | Owning layer | Examples |
|---|---|---|
| Input/configured policy | controlled workbook/config parsing | participation targets, season window, source configuration |
| Domain facts and reusable rule math | small planner-independent deterministic modules | hosting targets, coverage and responsibility facts (`hosting.coverage`, `hosting.responsibility`), placement state classification/normalization across every path and stable unresolved-placement finding identity (`placement_normalization`, `placement_findings`: placed/provisional vs unplaced), participation target/hard-max resolution, deviation metrics and avoidability classification (`participation_targets`), canonical holiday/date admissibility (`date_policy`), participant eligibility, validated club profiles (`clubs.profiles`) and availability/resource facts |
| Hard/required verification | canonical verifier | host representation, explicit participation hard maxima, collisions, required obligations, unexplained responsibility transfer, canonical excluded/holiday dates |
| Operational acceptability of an automatic repair (distinct from hard validity) | planner-independent `operational_acceptability` predicate + canonical mutation boundary | reject/classify a candidate that *newly* introduces a `fixed_busy`/manual external-calendar placement, a host with an untrusted calendar, unresolved/manual placement work, or a host-confirmation (`movable_busy`) dependency relative to the canonical baseline; only a scoped placement exception (`season/placement_exceptions.py`: exact placement, rule codes, actor, reason, source, reviewed revision; stored in `decisions/protections.json`) authorizes one, via `application/canonical_season/placement_authorization.py`; re-checked at `season move` / `batch` / `apply-repair` and used to filter the auto-applicable Pareto set, which never consumes an exception. Whole-season `season apply`/`replan` before sealing keeps the `--allow-*` flags. `season audit-placements` reports the result read-only |
| Durable semantic request constraints | planner-independent `request_constraints` model/verifier + baseline-aware comparison + canonical-season application boundary | typed identity/validation and derived satisfaction for `team_unavailable`/`minimum_gap`/`opponent_avoidance`; every schedule-changing canonical commit (`move`/`swap`/`apply`/guest lifecycle/repair/batch) classifies the candidate's violations against the promoted plan, so an unchanged pre-existing violation stays visible debt while only a newly introduced or worsened violation is refused, until an operator explicitly releases the constraint |
| Global operator banned dates | canonical `canonical_banned_dates` record + projection into the existing `manual_adjustments.banned_dates` read path | one durable record per date with request/actor/note provenance and add/list/remove lifecycle; recording is a policy-only write allowed while the date is still in use; the existing `banned_date_used` hard rule and every date-changing consumer (move/batch/repair/search/candidate-weekend/optimizer/replan) read the projected set, so the same source of truth is never duplicated |
| Season holiday-date exceptions | canonical `canonical_holiday_exceptions` record + projection into the existing `date_policy` read path | one durable record per exact date with reason/actor/timestamp provenance; removes only the derived holiday-policy exclusion for that date and never an explicit canonical banned date; recording/removing is a decision-only write that advances the canonical-state revision without moving tournaments |
| Soft deterministic measurements | scorecard/fairness measurement | hosting deviation, bounded participation target deviation/avoidability, temporal spacing, intra-club home representation (`home_representation.py`), per-squad club-level opponent diversity/exposure (`opponent_diversity.py`: opposing club within an age group, games when generated else an explicitly named co-attendance proxy); the shared `quality_objectives` module owns which soft quality metrics are compared and in which direction |
| Feasible repair/action enumeration | canonical application/decision capability | common `local_repair_options` boundary over small planner-neutral providers: `rehost_tournament`/`remove_tournament`/participant repair for `host_team_missing`, `fill_participant`/`swap_participant` for an underfilled roster, `move_same_host_date`/`move_same_host_start_time`/`swap_compatible_tournament_placement`/`interpret_calendar_event_as_movable` for a manual placement, same-age rehost for a hosting-balance/coverage deficit (`hosting.balance_repair`), `replace_participants` roster substitution that keeps an already-valid placement for a double-booked/duplicated participant (`placement_preserving_roster_repair`), bounded participant/host search for a participation strong-goal deviation (`participation_deviation_repair`), `move_to_movable_capacity`/`move_to_movable_capacity_reselect_participants` for verified host-controlled ice, ranked conflict-aware manual candidate weekends (`candidate_weekends`) as read-only evidence, materialization of a genuine unplaced obligation into a verified tournament (`unplaced_placement_repair`) with its coupled capacity-release/cross-age dimensions and per-finding search coverage, bounded cross-age coupled placement + same-age roster repair for a `temporal_clustering` finding (`coupled_placement_repair`, including a same-club/same-age sibling substitution when a hard-valid exchange would otherwise materially regress a multi-team club's individual team), bounded same-club sibling rotation / coupled home + away swaps that rebalance a multi-team club's intra-club home representation without moving host/date/arena (`home_representation_repair`), bounded same-club/same-age sibling substitutions that redistribute an aggregate-complete but label-uneven club participation pool without moving date/host/arena/slot or touching guest reservations (`intra_club_distribution_repair`), bounded neighborhood search (`search_neighborhood_repair`) for a locally searchable hard finding no direct option repairs, batch relocation of tournaments off canonical excluded dates (`date_policy_relocation`), manual-placement fallback |
| Multi-objective comparison | canonical `pareto` module, shared `quality_objectives` and `repair_adoption_guard` | the one dominance relation and bounded per-objective-extreme down-select shared by Stage 3's multi-objective search and promoted-season maintenance, plus the one planner-independent quality objective vector/comparison derived from `score_candidate`; callers own only how they combine their own defect dimensions with the shared quality vector. `repair_adoption_guard` owns the cross-rule before/after adoption verdict for canonical roster repairs (resolved/new/persisting finding inventory vs current and the accepted season baseline, coded material regressions with explicit per-code operator overrides, and normalized-assignment cycle detection over a bounded pass ledger), and the catalog-driven `season_wide_audit` completion gate; the atomic mutation boundary still re-verifies and enforces |
| State mutation and persistence | canonical application/season operation | atomically apply validated changes while respecting locks/approvals; on a sealed season a scoped mutation is authorized only by the application layer re-running the exact typed operation (move, swap/replace/remove participant, bounded repair option) at the apply boundary and requiring the submitted candidate to equal the reproduced result as a whole plan (excluding only reconciliation-owned derived/reporting projections) -- a caller-built contract, mode string, affected-id list or capability object is never authorization, and unrelated obligations, games or placement/host-confirmation metadata may not drift; one-tournament roster substitution (`CanonicalSeasonService.replace_participant`, CLI `season replace-participant`) for replacing one participant with a registered same-age team without moving placement/host; one-or-more-tournament participant removal with no replacement (`CanonicalSeasonService.remove_participant`, CLI `season remove-participant`) that regenerates the reduced field and, for a genuine season/age-group withdrawal, records a durable revision-bound eligible-pool reduction for the whole age group from the earliest affected tournament (`participation/withdrawals.py`) without rewriting the registered roster or earlier completed tournaments, verified independently by the `withdrawn_team_participating` rule and reversed only by a verified `season release-withdrawal` (which refuses a premature release and can atomically restore the participants) while keeping provenance; compose several explicitly scoped mutations against one in-memory candidate and commit once (`CanonicalSeasonService.batch_maintenance`, CLI `season batch`) when a repair couples several operations; the batch applies the same baseline-aware request-constraint comparison as the single commands |
| Baseline generation/search | planner/optimizer implementations | propose candidates using the shared domain facts; never redefine the rule |
| Rules/report/export | rules model and renderers | display serialized/recomputed facts; never become the business-policy engine |
| Agent judgment | shared RVV decision protocol | choose among repository-exposed valid actions for soft trade-offs |
| Harness adapters | transport/UI only | parse/display/invoke; no independent scheduling policy |

The dependency direction for a scheduling rule is therefore:

```text
controlled policy / current evidence
        ↓
planner-independent domain facts + rule math
        ↓
verification + deterministic measurements
        ↓
validated feasible actions
        ↓
canonical mutation/persistence
        ↓
rules/report/export rendering
```

Generators and optimizers may consume these rules to construct candidates, but they do not own them. A rule that must remain true after later mutations must be independently measurable/verifiable outside the generator that produced the original candidate.

### Canonical rule catalog

`tournament_scheduler/rules/catalog.py` is the one searchable, metadata-only registry of every active scheduling semantic: its stable ID, primary classification (`hard_constraint`, `operational_obligation`, `soft_objective`, `operator_decision`, `fact_evidence_semantic`), meaning, canonical owner/facade, input source, verifier/measurement owner, mutation/search providers, evidence projection, tests, status and the small amount of `precedes`/`depends_on` precedence that actually matters. The generated agent-facing table lives in [`architecture/rule-catalog.md`](architecture/rule-catalog.md) and is kept current by `scripts/render-rule-catalog.py`.

The catalog is navigation/identity only -- it never verifies, scores or generates rule code; the deterministic implementations it names remain the executable truth. The canonical verifier annotates each returned violation with its stable `rule_id`, the season-findings projector attaches each finding's `rule_id` (plus a `counts_by_rule_id` summary), quality/score metrics carry an `objective_id` for every registered score path, and the per-run Rules ("Regler") model attaches the matching `catalog_id` plus the catalog's classification/meaning/owner. The Regler HTML and rules report also render a reference section generated directly from `rule_catalog.active_catalog_references()`, so the surfaces consume one identity instead of maintaining a second semantic list. `tests/test_rule_catalog.py` guards against duplicate IDs, unregistered public verifier codes or season finding codes, unregistered quality score paths, ambiguous finding-code ownership, invalid precedence references, owner/test drift and a stale generated table.

For hosting, the catalog makes three separate semantics with precedence explicit rather than collapsing them into vague "hosting fairness": `hosting_age_group_coverage` (operational obligation owned by `hosting_coverage`'s coverage-floor/target math) precedes `hosting_proportional_balance` (soft objective), and `hosting_responsibility` (cross-path invariant owned by `hosting_responsibility`) keeps an assigned burden with the club that owes it through placement/repair/search. A structural shortfall (fewer tournaments than club x age-group coverage obligations) is surfaced as an unresolved coverage obligation, never hidden inside the soft balance score.

### Participation targets are strong goals, not hard caps

Participation targets (`deltakelser_per_lag_før_jul` / `_etter_jul`) are owned by the planner-independent `participation_targets` module. The module resolves the configured per-half/season target and any optional explicit `participation_hard_max`, computes bounded deviation metrics and classifies every remaining deviation as `avoidable`, `proven_infeasible`, `bounded_search_exhausted` or `operator_accepted`. It also owns the **club x age-group x scope player-pool view**: for every club's registered teams it sums the aggregate target and actual participations, keeps the exact per-team distribution and classifies the pool (`complete`, `intra_club_distribution`, `minor_club_pool_shortfall`, `material_club_pool_shortfall`, `single_team_deviation`, `over_target`). That classification is the single source of truth for whether a residual is a genuine club/player-pool shortage or only an imbalance between nominal team labels, so no caller has to infer "players can simply be shuffled" from team names. `verify_candidate` reclassifies ordinary target deviation as non-blocking strong-goal evidence; only an explicit hard maximum is a hard (and operator-waivable) rule. Candidate comparison (`stage3_ab`), the Pareto archive, the Stage 3 `DecisionContext`, `season_maintenance` findings/objectives and `publication_readiness` consume the club-pool-aware evidence, so a worse-but-avoidable participation regression cannot be promoted over a lower-priority quality gain and an aggregate-complete but label-uneven pool is not treated as an equal-weight unresolved shortfall (nor does it trigger repair search or block publication by itself). `bounded_search_exhausted` is never presented as proof of unavoidability. `operator_accepted` is an explicit, durable operator decision rather than a verifier finding: canonical season maintenance persists it in `decisions.json`, injects it as the verifier's per-team `search_evidence`, and the acceptance is honoured only while it still covers the current deviation. Its `scope`/`direction`/`target`/`accepted_deviation` bound is owned by `participation_targets.evidence_covers_deviation`, so a target change or a worse deviation deterministically re-surfaces the deviation as a finding instead of masking an avoidable regression. The schedule and the configured target are never edited by an acceptance.

Likewise, renderers and generated HTML must consume authoritative serialized/recomputed state; they must not infer or repair scheduling policy themselves. Presentation order is one such renderer concern with a single canonical definition: `models.tournament_chronological_key`/`chronological_tournaments` order by full ISO date (so a season crossing New Year stays chronological) and then by deterministic same-day tie-breakers (start time, age group, arena, host club, stable tournament id). The HTML exporter serializes that order and the browser schedule renderer re-sorts defensively, so no view depends on the incidental order of `SeasonPlan.tournaments`, which candidate refinement, repair or adoption may permute without changing any scheduling fact.

### Holiday/date admissibility is one canonical hard rule

Date admissibility is owned by the planner-independent `date_policy` module: it derives the excluded dates (the Monday-Sunday week containing a Norwegian public holiday and the weekend immediately before a holiday) for the planning window, applies any canonical `holiday_date_exceptions` to remove only those derived exclusions for exact dates, and it is the single implementation the initial scheduler's `HolidayConflictChecker`, the normalized `planning_problem` (`date_exclusions` / `holiday_date_exceptions`), every repair/optimizer date move and `verify_candidate` read. The verifier re-derives the exclusions from the planning window itself instead of trusting the planner that produced the candidate, so a candidate a later optimizer/repair moved onto an excluded date fails final verification (`holiday_date_used`) no matter which path created it, and the active excluded dates are surfaced as `holiday_dates_not_used` rules evidence. Explicit operator banned dates are composed separately through `manual_adjustments.banned_dates` and take precedence over a holiday-date exception.

Because consecutive hard violations of the same rule block every single-tournament repair (each commits only a fully verified candidate), `date_policy_relocation` owns the batch capability: it relocates every excluded-date tournament to an admissible date for the same responsible host, or -- when the bounded search finds none -- demotes the obligation to an explicit `unresolved_tournament_placements` item with its per-date rejection evidence rather than leaving it scheduled on a forbidden date. It is exposed through the same `local_repair_options` findings/repair/apply boundary as every other provider.

### Request-constraint acceptability is baseline-aware

A typed request constraint is a durable maintenance requirement checked on every schedule-changing canonical commit (see the durable-request-constraints row in the implementation map). Acceptability is a baseline question, not simply "does the candidate satisfy every constraint?": `request_constraints.compare_constraint_violations` compares the promoted plan and the candidate, keys each violation by its constraint identity plus the exact entities/facts it covers, and classifies it as introduced, worsened, unchanged, improved or resolved. A candidate is refused exactly when it introduces a new violation or worsens an existing one; an unchanged pre-existing violation remains visible, actionable debt and never vetoes an unrelated `move`/`swap`/`apply`/repair/guest change. Because the identity includes the constrained tournament/date/pairing, a candidate that touches the constrained scope is re-evaluated rather than grandfathered: moving a violating tournament onto another unavailable date, adding a conflicting pairing or shrinking a minimum gap is rejected. Direct mutation, dry-run, repair adoption, bounded search and the batch boundary all use this one comparison; explicitly releasing the constraint is the only way to remove its debt, and hand-editing canonical JSON is prohibited.

`CanonicalSeasonService.batch_maintenance` (CLI `season batch`) remains the atomic owner for coupled repairs: an explicit declared scope plus `move`/`swap_participants`/`add_participant`/`replace_participant`/`remove_participant`/`cancel`/`restore`/`add_tournament` operations are applied to one in-memory candidate using the same mutation helpers (`_apply_move_to_plan`, `_apply_swap_to_plan`) the ordinary commands use, out-of-scope tournaments are frozen, and the complete authoritative gate set runs once on the final candidate (the baseline-aware request-constraint comparison, the independent hard verifier, operational acceptability, locks, existing change protections, guest-reservation integrity, hosting responsibility and per-team consequences). It refuses the whole batch, naming the out-of-scope operation or changed id, if any gate fails or a tournament outside scope changed, and otherwise commits exactly once with a `batch_maintenance` history record keyed by the operator's stable request-id.

### Global operator banned dates are one canonical policy record

A tournament dated before today has been **played**, and every canonical write keeps its placement, length, roster, guest places and cancellation. `season.completed_tournaments.played_tournament_changes` owns the comparison; `canonical_season.played_lock` enforces it in `lifecycle._commit`, which every write passes, and adds the same violations to the previews. It uses the Norwegian day of the write and takes no other day, so no option switches it off. The only way to change what was recorded is `season batch --played-correction "<reason>"`: all other gates still apply, and the reason is part of the reviewed token and the history. Each other write that may touch a played tournament names the one fact it may change: a confirmed booking the start and end on the same day, a rename the team names, a normalisation the arena spelling. The length comes from the ice-time configuration and its overrides, so the commit compares those too: `season set-ice-time-minutes` is refused, `season booking-set` with a stated start and end corrects when it ended, and `season follow-calendar` leaves played tournaments out. A booking confirmation that states another day is refused.

A date that is unusable for **every** tournament (a closed hall, a whole holiday weekend) is not a per-team request constraint. It is a canonical **banned date**, owned by `canonical_banned_dates`: one durable record per date with request/actor/note provenance and an add/list/remove lifecycle. The record is stored only in `decisions.json`; the existing `planning_problem.manual_adjustments.banned_dates` is a derived projection (`project_banned_dates_into_problem`) applied at every canonical problem boundary (`CanonicalSeasonService._resolve_plan_problem`, `season_maintenance.load_context`, `canonical_replan.replan_around_baseline`), so there is no duplicate policy in `plan.manual_adjustments` and no second verifier. The existing `banned_date_used` hard rule and `date_policy.problem_forbidden_dates` (used by the optimizer, candidate-weekend enumeration and unplaced-obligation materialization) are the single read paths. Recording a ban is a policy-only write allowed while the schedule is still in use, mirroring `season add-constraint`: it reports the affected tournament ids, advances the canonical revision and lets the caller repair the scope with one `season batch`.

### Local repair-option families

A localized hard defect is repaired through the same validated action boundary as every other decision, not through another procedural pass inside the planner. `local_repair_options` is the single application entry point: each planner-neutral provider owns one finding family, enumerates hard-feasible options plus explicit per-candidate rejection reasons, and applies a selected option id atomically before the independent verifier runs. A local-search option's stable id names the deterministic request that reconstructs it (finding scope, seed and enabled move dimensions); it never embeds the produced candidate's fingerprint, because that candidate carries non-reproducible wall-clock instrumentation and would give the same option a new id on every enumeration. A CP-SAT option's id does embed the fingerprint of the plan content it produces, because that solve is limited by work and must reproduce exactly. An apply recovers the option's own dimensions from that id, so a caller does not have to replay the search flags.

```text
finding (host_team_missing, bye_team_not_allowed, ...)
        ↓
providers enumerate legal options + rejected alternatives
        ↓
DecisionContext exposes stable option ids to the controller
        ↓
controller selects one option id
        ↓
atomic mutation -> games regenerated -> full independent verification
```

A provider never weakens a hard rule, never transfers an obligation implicitly and never hides a legal option behind an ad-hoc ranking. When no local option verifies, the controller may request a bounded broader search or escalate with the recorded rejection evidence.

When none of the direct options is legal, the `search_neighborhood_repair` provider runs the generic Stage 3 local search over an explicit neighborhood -- every tournament in the age group(s) touched by a *locally searchable* hard finding (`host_team_missing`, `excluded_host_club_used`, `club_hard_max_exceeded`, `duplicate_participation_same_date`, `duplicate_team_in_tournament`, `arena_interval_conflict`) -- and freezes every tournament outside it. Inside the neighborhood it may only re-pair participants and reassign the host to a club already represented by that tournament's own teams, and every seed's result must pass the full independent verifier, strictly reduce hard violations, **and not increase any club's hosting excess over its canonical target** before it is exposed as an option id. A plan whose remaining hard findings are not locally searchable (for example `unregistered_team`/`date_outside_window`), or a soft manual placement, keeps the ordinary controller context rather than being replaced by a solver pass. An optional finding scope restricts the neighborhood to one selected finding's age group/tournament, and the enabled move dimensions (participants/host/date/slot) are explicit, so an unrelated finding never forces a season-wide search.

The strong-goal families are owned the same way. `hosting.balance_repair` turns a club x age-group hosting deficit (coverage or proportional balance) into a same-age rehost option where the deficit club already participates, reassigning the physical host and arena to the deficit club and keeping every other tournament frozen. A rehost is exposed only when it is hard-valid, keeps hosting responsibility with a club that owes it, and **reduces the selected deficit without increasing any other club's deficit** -- relocating the shortfall is rejected with explicit evidence. When no direct rehost verifies, the provider runs a bounded `optimize_candidate` neighborhood over the finding's age group with the requested dimensions and exposes only verified deficit-reducing results. `participation_deviation_repair` does the same for one selected participation strong-goal deviation, keyed by club/team label, age group and period so multi-age clubs cannot collide; legacy selectors that omit age group must be explicitly disambiguated. It preserves its `avoidability` classification: a `bounded_search_exhausted` deviation is reported as a bounded-search outcome, never as `proven_infeasible`, and an `avoidable` deviation is never made worse. Deviations classified `intra_club_distribution` (an aggregate-complete multi-team pool whose labels are uneven) are not surfaced as repair findings at all -- the club already received its player-pool capacity, so no search is spent rebalancing labels.

`season refresh-calendars` is the canonical maintenance boundary for advancing external availability evidence on an already promoted season. Its semantic calendar/source fingerprints hash normalized event, coverage and effective source-policy facts as order-independent multisets; duplicate cardinality and material date/time/venue/title/source-identity changes remain significant, while fetch time, run/cache identity and cache age are separate provenance and never alter those fingerprints. The calendar's own event id (iCal UID, StyledCalendar id, Sportello booking id, BRP order number) is stored with each event and with each active association whose event is unchanged. It is identity and not content, so it alters no event or evidence fingerprint. It is used only when exactly one event of the club has it. By default it reruns Stage 2 with all canonical configured sources and replaces the calendar facts in the promoted verification context; with `--club <name>` it passes only that club's configured sources to Stage 2 and merges only that club's fresh source/calendar facts, preserving every unrelated club's promoted evidence and source policy. Both forms record before/after evidence fingerprints and per-source fetch provenance, re-verify the unchanged schedule, advance the canonical-state revision, and mark existing export/audit evidence stale. The promoted source configuration (source identity/URL plus the effective code-owned Stage 2 dispatch engine, trust/classification and coverage facts) is persisted as a source-policy fingerprint; a full refresh whose current workbook source configuration differs is refused unless the operator explicitly accepts the source-policy change, while a scoped refresh compares and optionally accepts drift only for the target club, so unrelated current-workbook edits cannot redefine or block maintenance of other promoted evidence. The complete previous calendar payload and source policy are archived content-addressably in the same atomic canonical-state commit as the reference to them, so the replaced evidence is reconstructable even on a season's first refresh after promotion and the reference can never dangle. The refresh itself never moves tournaments; the CLI command then runs `calendars.follow_calendar` (also `season follow-calendar`) as its own commits, which is the single owner of making the plan adopt a trusted calendar's time: it binds a tournament's own unambiguous event through `confirm_calendar_booking`, ends a booked tournament with an unstated end at the next fixed event, and returns every unclear case for review. The refresh never edits rosters, changes approvals/protections/request constraints, or treats approvals as waivers for newly discovered calendar conflicts; those conflicts surface through ordinary verification/findings and are compared against the existing season-quality baseline as NEW/REGRESSED unless the operator later explicitly rebaselines. Separate per-tournament booking evidence records whether a host-calendar review found a matching booking, found no booking, was ambiguous, was not checkable, or has gone stale; this booking status is independent of approval state and is projected into the season-plan cards and heatmap as operational follow-up evidence rather than changing the schedule. Calendar overlap is occupancy evidence, not proof that the interval is this tournament, and calendar absence at the current canonical slot is not accepted booking authority: a pending/approved tournament whose slot has no covering event remains non-binding evidence unless the assessment can prove a trusted, complete, coverage-proven source window for that tournament date. In that narrow case the assessment reports `presumed_unscheduled` with negative-evidence provenance; it still never cancels the tournament or creates `confirmed_not_booked`. Source coverage is separate from event-level positive evidence: authentic observed events from partial/complete, non-fabricated sources may be shown as booking candidates even when the source cannot prove absence/free ice, while suspicious/failed/untrusted/fabricated sources stay non-actionable. `confirmed_booked` comes solely from an explicit event-to-tournament association created by `confirm-calendar-booking`; that accepted authoritative event first aligns canonical date/start/booked duration to the source interval, retains the prior planned interval in audit history, and reports any format/governing feasibility concern separately from booking identity. Only explicit source/operator rejection evidence may assert `confirmed_not_booked`. The booking-status projection enforces those invariants: a persisted positive evidence record with no currently-valid association (a legacy overlap match, or one whose association was released) and a `confirmed_not_booked` record derived only from current-slot absence are surfaced as requiring review rather than as `confirmed_booked`/`confirmed_not_booked`; the advisory crosswalk separately exposes changed-slot review, presumed-unscheduled and unknown/uncheckable operational states. A separate durable `manual_booking_assertions` overlay in `decisions.json` carries explicit operator/club conclusions for tournaments no calendar can resolve. It is revision-bound to the current canonical occupied interval, has typed `authority=manual_club_confirmation` (or `manual_club_confirmation_interpretation` for a deliberately accepted club-wide interpretation), and projects as `manually_booked`/`manually_not_booked`; a routine `reconcile-calendar-bookings`/`refresh-calendars` never erases or demotes it, a conflicting calendar association surfaces a review conflict rather than overwriting it, independent actionable calendar warnings stay visible, and any material canonical slot change stales it. A stale assertion is replaced directly by re-confirming the new slot with fresh source provenance while the previous record is retained as superseded audit history; a positive confirmation requires a traceable source reference or rationale. Canonical maintenance candidate checks use the same accepted-booking interval classifier as findings/export for exact current intervals, so an unchanged accepted short booking remains follow-up evidence during unrelated repairs while a changed, stale or unaccepted interval remains a hard governing-floor violation.

`season reconcile-config` is the matching maintenance boundary for promoted config-owned facts whose semantic contract changed after promotion. It compares the promoted verification-context config with the current canonical input contract, applies only recognized semantic migrations that preserve the already-reviewed operational meaning (for example legacy ice-time values whose old effective occupancy was `stored + 5 * actual_round_count`), re-verifies the unchanged plan under the migrated config, and commits one auditable canonical revision. It does not copy arbitrary current workbook values into a promoted season, does not move tournaments or change rosters/approvals/protections, and refuses persistence when a difference requires replanning/operator intent or the preserved occupancy reveals a real hard conflict.

`season_maintenance` is the harness-neutral application surface that makes this same boundary available over a promoted canonical season. `season findings` recomputes findings from the canonical plan with the independent verifier -- never the snapshot promoted with the season -- and binds each to the canonical revision. A genuine unplaced obligation is surfaced from `unresolved_tournament_placements` with its own stable finding id (it has no tournament id), while a tournament the planner marked as an unresolved manual placement is surfaced even when its provisional slot is calendar-free (the marker is a plan-level fact). A manual placement whose responsible host has trusted host-controlled movable ice is additionally exposed as a dedicated `movable_capacity` finding carrying `requires_host_confirmation` -- so the harness selects the ice opportunity directly instead of reconstructing it from provider options. `repair-options`/`search` enumerate the owning provider's verified alternatives for one selected finding; these commands treat tournaments before their reference day (`--as-of`, default today) as played and never change them; and `apply-repair` re-derives the selected option against the current revision and persists it through the same atomically-verified `apply_candidate` boundary (locks/approvals, full verification and the responsibility guard all apply). A stale revision is rejected without touching canonical state, and a successful apply returns the new revision plus a deterministic, repository-computed before/after delta. Findings are independent facts, so the harness chooses which one to address next rather than processing a repository-defined queue. Both `repair-options` and `search` measure every returned option on one canonical "lower is better" objective vector -- hard violations, unresolved hosting obligations, hosting-balance imbalances, manual placements, club-pool-unresolved participation deviations and avoidable deviations, host-confirmation dependencies, and changed-tournament count -- merged with the shared planner-independent Stage-3 quality objectives (`quality_objectives`: club-pool-unresolved participation deviation/avoidability, opponent diversity, turnaround spacing, same-club clustering, hosting spread, temporal coverage) and canonical travel (`total`/`max per team`) -- by reproducing the option and re-verifying its committed candidate, and report a bounded non-dominated `pareto` set (`non_dominated_option_ids` plus a small per-objective-extreme `representative_option_ids`). Each option also carries `quality_vs_current` (the same `compare_quality_scores` comparison Stage 3's promotion gate uses, measured against the current canonical plan) and its `travel` metrics, and the apply delta returns the same quality/travel before/after evidence so no consumer reconstructs quality arithmetic. A verified option strictly worse everywhere than another is therefore never presented as an independent trade-off. The dominance relation and down-select are the shared `pareto` module Stage 3's multi-objective search also uses, and the quality vector is the shared `quality_objectives` module; only the maintenance defect/cost dimensions are maintenance-specific. For a participation finding the harness may instead persist an explicit `operator_accepted` decision (`season accept-deviation`/`revoke-acceptance`), which is a durable operator record in `decisions.json` -- not a schedule mutation -- and is injected into the same verifier so an accepted deviation stays visible but stops being treated as unresolved. Accepting never changes the target or the schedule, and the acceptance stops applying once the target changes or the deviation gets worse.

### Accepted quality debt is one season-quality baseline, not a waiver

A promoted operational season usually carries accepted, non-hard deviations that cannot realistically be eliminated (season capacity, arena availability, excluded weekends, club constraints). Re-surfacing them as open work on every maintenance change makes it hard to tell whether a requested change introduced a *new* problem. The **season quality baseline** (`tournament_scheduler.season.accepted_baseline`, lifecycle `CanonicalSeasonService.season_baseline_*`) is the one regression reference for that purpose.

It is deliberately separate from every adjacent concept:

- **canonical schedule truth** (`season/<season>/schedule.json`) is the actual placement/roster state; the baseline never edits it;
- **operator waiver** is a narrow, authorized exception to one classified *hard* planning rule;
- **participation acceptance** (`operator_accepted`) is a decision about one bounded participation strong-goal deviation, bound to its scope/magnitude;
- **season baseline** is a full-season comparison over every non-hard finding, recording stable finding ids plus measured severity, not aggregate counts.

The baseline record (persisted in `decisions.json`) stores the season, source canonical-state revision, schedule fingerprint, a finding-context fingerprint, creation time/actor/note, and per finding the stable `finding_id`, `code`, `category`, `rule_id`, measured values and search-coverage state. Comparison classifies each fresh finding as `KNOWN`, `IMPROVED`, `RESOLVED`, `REGRESSED` or `NEW` from its own measurement, so a replaced finding with unchanged counts is still a regression and a participation shortfall going from `-1` to `-2` is `REGRESSED` despite the same id. Hard findings are never baseline-eligible: `season baseline create`/`advance` refuse while hard verification fails, and hard findings remain blocking and visible in the default `season findings` view. `advance` is permitted only when there are no `NEW`/`REGRESSED` findings and records the prior baseline and comparison in `decisions.json` history; a worse/new state requires an explicit replacement decision. Baseline mutations are decision-only writes, so they advance the canonical-state revision but not the schedule fingerprint when no tournament changed, and the active baseline is exposed in canonical export evidence and the audit context.

A manual placement can also be blocked by an *ambiguous* scraped event nothing configured has classified. The `host_placement_repair` provider then offers an `interpret_calendar_event_as_movable` option alongside the same-host moves: the controller may request an inferred `movable_busy` interpretation, which is recorded as a `calendar_interpretations` overlay on the candidate and re-applied by the independent verifier. Only an `unclassified` interval is eligible, the source calendar is never edited, and the resulting placement is host-confirmation-gated exactly like a configured movable interval.

When configured host-controlled capacity already exists, `movable_capacity_repair` turns that fact into bounded responsibility-preserving alternatives. For an unresolved same-host placement it may move the tournament into a configured `movable_busy` window and, when the current roster conflicts on that date, rotate a small number of same-age participants while keeping the responsible host represented. Each alternative is exposed through `local_repair_options`, retains `requires_host_confirmation`, and must pass the full independent verifier before the controller can select it. The provider does not transfer hosting responsibility or add harness-local scheduling policy.

When the placement itself is already legal and the blocker is only *which* teams are selected, the repair-cost order starts with `placement_preserving_roster_repair`: a `duplicate_participation_same_date`/`duplicate_team_in_tournament` finding is first offered as a verified same-age participant substitution that keeps the host, date, arena and start time byte-identical (games are regenerated and the whole candidate re-verified). Replacements are ranked by canonical participation need so the repair tends to improve balance, and the runtime-host-representation rule is enforced on the resulting roster. A valid placement is therefore never discarded -- by a date move or a broader neighborhood search -- merely because the initially selected roster conflicts, as long as a hard-valid lower-cost substitution exists. Only when no substitution verifies does control escalate to the date/host or bounded-search providers.

When an obligation is still unresolved, the same provider also attaches a ranked, **conflict-aware manual candidate-weekend shortlist** (owned by the planner-independent `candidate_weekends` module). For each bounded same-host weekend it reuses the normalized availability facts (`free` / `movable_busy` / `unknown`) and checks the proposed roster against the candidate's existing team/date occupancy, so a weekend whose current roster already plays that date is never suggested as usable -- it is recorded as a `team_already_plays` rejection. Suggestions carry the concrete interval, availability classification, host-confirmation requirement and the calendar event, and the bundle states whether the bounded date set or the search budget ended. This is evidence only: the module never mutates the candidate and a real placement still goes through a validated, independently verified repair option. The same read-only evidence is projected into the operator manual view through `host_placement_repair.collect_candidate_weekend_evidence`: `manual_schedule.html` groups every finding for one underlying tournament/obligation into a single work item, renders the ranked suggestions plus deterministic rejection reasons, and stops treating an unresolved placement as a confirmed arena/time booking (in both the manual view and `season_plan.html`).

An unresolved obligation is *planning work*, not a scheduled tournament, so the placement providers above cannot repair it in place. `unplaced_placement_repair` owns the materialization step: for one obligation it walks the repository-owned ladder (same-date start time, same-host date, bounded host-representing participant reselection, capacity release, coupled cross-age exchange, then the full bounded neighborhood), builds a real `Tournament` (verified date, the responsible host's arena, start time, final roster, freshly generated games), removes the obligation and runs the full independent verifier. A coupled capacity-release option moves a scheduled tournament that consumes the responsible host's shared arena/time -- including another age group, because arena/time rather than age group is the constrained resource -- while keeping that blocker's own host/arena, so hosting responsibility never transfers. Each obligation reports which supported dimensions were attempted and which remain untried: `option_available`, `search_incomplete` (untried supported dimensions remain) and `bounded_search_exhausted` are distinct. `proven_infeasible` is only ever reported from a durable, obligation-specific proof that the whole declared search scope was covered under the recorded search capability and authoritative capacity/calendar fingerprint (`placement_infeasibility.py`): a bounded exhaustion alone, or an exhaustion under a superseded capability or changed capacity facts, stays actionable and retryable. A dimension whose hard precondition is unmet for the obligation (participant reselection when the current roster collides on no tried date) is reported separately as `inapplicable` and excluded from `untried`, so coverage can reach `bounded_search_exhausted` instead of remaining `search_incomplete` forever and inviting an unbounded retry of a search that can never run; reselection applicability is evaluated against every date it would be attempted on (source and alternate), not only the source date. A persisted planner marker (`bounded_repair_exhausted`) is bound to the search capability that produced it (`search_capability.py`), so widening the ladder makes the marker stale/retryable (`search_coverage.capability_stale`) instead of inheriting a superseded result; the capped alternate-date/roster/capacity search samples the whole allowed start-time day rather than only its first morning entries. `season findings`, `repair-options`, `search` and `apply-repair` all consume the same provider, so the harness chooses among returned hard-valid options instead of reconstructing placement logic.

### Responsibility is separate from automatic placement

For hosting and similar obligations, distinguish the domain responsibility from whether a verified automatic slot currently exists. Calendar convenience must not silently transfer responsibility to another club.

Canonical behavior is:

```text
assign fair/intended hosting responsibility
        ↓
try verified automatic placement on the selected date
        ↓
try bounded responsibility-preserving repair
(same responsible host on another legal date/slot; roster alternatives that keep it represented)
        ↓
slot exists              no trustworthy/legal slot after repair budget
    ↓                              ↓
automatic placement      keep responsibility with intended host
                         as an unresolved placement finding
                         (no tournament materialized)
```

An unresolved placement is planning work, not schedule state. The planner must not materialize a fake `Tournament` on the originally desired date/arena/start time: that object would be indistinguishable from a real placement to every season-plan consumer (participation, opponent/game counts, hosting counts, chronological schedule and every CSV/XLSX/Spond/ICS/club export). It is instead recorded in `SeasonPlan.unresolved_tournament_placements` with a stable finding id (owned by `placement_findings`, independent of any tournament id) and the attempted-search evidence (responsible host, hosts searched, same-host dates checked, bounded-repair exhaustion). It stays visible in `manual_schedule.html`, the finding surfaces and the audit evidence, and keeps the responsible club's hosting obligation unresolved -- an unplaced obligation never counts as successful hosting or as a played game.

The three placement states are therefore distinct:

```text
placed                    concrete date/arena/start time, verified against the planning contract
                          -> belongs in plan.tournaments and every season export
provisional/confirmation  concrete but unconfirmed placement (host-controlled movable ice, or an
                          unavailable/untrusted calendar the operator intentionally keeps)
                          -> a real Tournament carrying requires_host_confirmation/manual_booking_reason,
                             rendered visibly as provisional, never as verified free ice
unplaced                  the deterministic search ran and found no legal/free placement
                          -> an unresolved_tournament_placements finding only; no Tournament object
```

A manual-placement tournament still counts toward the intended club's assigned hosting burden; an unplaced obligation likewise keeps that responsibility visible. Another club must not absorb that tournament merely because it has easier or more abundant ice, unless an explicit validated operator/decision action intentionally changes the hosting responsibility.

The state model has one semantic owner, `placement_normalization`. `classify_tournament` decides placed/provisional/unplaced from the tournament, the normalized calendar evidence and the operator approval state (an explicit approval or placement lock is confirmation, so an approved placement is never demoted); `normalize_unplaced_placements` removes the unplaced tournaments and hands them to `unresolved_tournament_placements`, reusing any richer obligation the plan already carries for that slot. Every path uses it, not just the initial slot search: the arena-conflict decision demotes through `demote_tournament_to_unplaced` instead of leaving a `start_time=None` placeholder in `plan.tournaments`, and the Stage 4 export chokepoint normalizes the plan immediately before verification and serialization, so an already-generated pre-fix plan is corrected without a Stage 1-3 regeneration. A canonical season can also be upgraded in place with `season normalize-placements`, which re-verifies and reconciles the derived projections before committing a new revision.

A tournament whose concrete interval overlaps a trusted/fixed external booking with no accepted alternative is *unplaced*, not provisional: it must not be exported as scheduled hockey while a verifier finding says that same object is unusable. The movable/confirmation-required and unavailable/untrusted-calendar cases stay provisional and visibly marked. Normalization does not paper over a malformed candidate: a bare missing `start_time` with no manual/unplaced marker is left for the hard verifier to reject rather than silently converted into work that hides the defect.

The rule has one planner-independent semantic owner, `hosting_responsibility`: it derives the canonical target / actual / assigned / manual-placement facts from the registration model and `hosting_coverage`, and compares two candidates to detect an *unexplained responsibility transfer* -- a club whose physical hosting excess over its canonical target grew without the canonical target itself changing. The proportional targets are derived from the **planned** season shape (a cancelled tournament and an unresolved placement obligation still count toward the responsible host's target), so a cancellation or placement shortfall never silently re-proportions hosting burden onto another club. Every candidate-changing boundary re-checks it and rejects or surfaces the change instead of committing it:

- repair/search providers reject a candidate that introduces a transfer (the bounded search never offers such a seed);
- the interactive Stage 3 capability guard refuses to commit a candidate revision that introduces a transfer, so the lifecycle controller only accepts capabilities whose result passes the canonical check;
- canonical `season replan --apply` refuses a candidate that transfers a club's obligation relative to the promoted schedule, and explicit operator host/date/arena moves remain the deliberate, audited mutation path;
- review/export evidence reports the responsibility ledger (target / assigned / automatic / manual) so a human sees any absorbed burden.

Registration or tournament-volume changes are a canonical fairness recompute, not an unexplained placement transfer: the target math changed, so the guard skips that age group rather than mislabeling the legal redistribution.

### Tournament ice occupancy is the configured booking window

`ice_time_minutes` is controlled input for the **total occupied/booked ice interval** of a tournament in that age group. It is not a base game duration. The canonical occupancy used by placement, calendar-conflict checks, arena overlap checks, optimization and exports is therefore:

```text
tournament_occupancy_minutes = ice_time_minutes
```

The game format supplies independent lower-bound validation:

```text
minimum_format_minutes =
    actual_round_count * (round_length_minutes + 5)

ice_time_minutes >= minimum_format_minutes
```

Governing or local minimum booking requirements are additional lower bounds on the configured value; they do not extend a tournament after placement. For the currently applicable RVV 3v3 groups where NIHF requires at least two hours per series round, the configuration must satisfy that floor independently of the round calculation.

The configured window may intentionally be materially longer than the playing-format minimum. For the 2026–2027 RVV season, that margin is deliberate operational capacity for ice preparation/resurfacing (including Zamboni time), setup/clearance of goals and dividers, team turnover and small delays, and it preserves the effective windows already used in the published plan/club ice bookings. Treat that margin as part of the occupancy contract, not as inefficiency to remove automatically. The approved per-age-group values live in `docs/rvv-miniputt-input-formats.md`.

This distinction is a cross-path scheduling invariant. Reusable occupancy/minimum-duration math belongs in a planner-independent deterministic owner and every slot finder, repair/search provider, verifier and renderer must consume that same contract. Do not compensate in a caller by adding setup/changeover/resurfacing minutes to `ice_time_minutes`, do not shrink the configured window merely to the format minimum, and do not let exports compute a different end time from the verifier.

A tournament instance may also carry a host-confirmed occupied duration that differs from its age-group default (for example two tournaments sharing a two-hour window). That is a decision-only `ice_time_minutes_overrides` overlay in `decisions.json`, recorded with `season set-ice-time-minutes` from an explicit host-confirmation reference or rationale and released with `season clear-ice-time-minutes`. The overlay is projected into the verification problem as `ice_time_minutes_overrides`; the planner-independent owner `occupancy.effective_ice_time_minutes` resolves the per-instance value, and arena-interval conflict verification, `confirm-calendar-booking` interval coverage and export/projection end-time rendering all consume that same resolution, so narrowing occupancy is always an explicit audited decision rather than a silent consumer-specific change. An override may not go below the actual-round format minimum or the applicable governing booking floor, and it advances the canonical revision so stale placement/booking evidence is invalidated.

### Calendar availability is a classification, not a boolean

Calendar evidence is normalized into explicit availability classes before planning, so occupied time is not automatically unavailable time:

```text
fixed_busy        cannot be displaced automatically (a genuine external booking)
movable_busy      host-controlled ice the club may move/replace (e.g. open ice)
free              verified free interval
unknown/untrusted cannot be assumed free
```

The planner-independent owner is `calendar_availability`: it defines the classes, applies per-club/source event-title rules and resolves legacy interval tags. Event titles are classified only through explicit `ClubCalendarSource.event_classification_rules` (for example Kongsberg's `Åpen ishall` is `movable_busy` for Kongsberg only) -- there is deliberately no global phrase table, because the same words can mean different things at another hall.

`pipeline.stage3_helpers._build_club_busy_intervals` carries the classification into the planner-neutral `planning_problem` contract, and `planning_contract` reads it: `external_calendar_conflict` only rejects `fixed_busy`; `movable_calendar_opportunity` exposes a `movable_busy` interval as a non-blocking candidate for its own host. The slot search and responsibility-preserving repair providers may use that candidate for the responsible host, but the resulting placement is never reported as unconditionally free: `verify_candidate` records it in `movable_allocations_used` with `requires_host_confirmation` and the event that must move, `publication_readiness` returns `REVIEW_REQUIRED`, and the audit evidence/context surface the normalized fact (host, date, interval, `availability: movable_busy`, calendar event, host action).

Completed tournaments are owned by `planning.completion`: a dated finding is completed when its date is strictly before the export as-of day (the Stage 4 build timestamp, never the wall clock), so output is deterministic for a given as-of date. Completion only affects action-oriented projections. `planning.readiness.publication_readiness` reports dated manual calendar/external-conflict findings and dated unplaced tournament placements before the as-of day as informational `completed_*` reasons instead of blocking ones, so a past unplaced obligation is historical debt and does not by itself block the audit. Undated season-level obligations (club x age-group hosting) and future dates keep blocking. The manual follow-up page omits completed entries and reports only how many were omitted. Verification results, participation/fairness, hosting-balance and history keep every completed tournament.

Which hosting findings a team change after publication settles is owned by `hosting.published_season`. The other effects of publication are owned by `placement.planning_leftovers` and `planning.readiness.for_season_phase`. The marker is the stored lifecycle state (`published_sealed`) and the recorded publications; there is no second one. An unplaced obligation is a *planning leftover* when the season is published and its `source_tournament_id` is in no recorded publication, or when the planner itself recorded it. If the origin cannot be shown, the obligation stays open. A canonical export marks leftovers with `planning_leftover: true`: the manual follow-up page and the rules report leave them out, readiness counts them as the informational `planning_phase_placement_leftovers`, and `season findings` reports them as `historical_planning_deviation`. They are not deleted: they still count towards planned hosting shares and can still be placed. A tournament that was published and then lost its place stays an open obligation. A published season also reports `hosting_balance_imbalances` and `participation_target_deviation` as informational reasons, because evening them out would move tournaments the clubs have booked. Missing tournaments, missing hosts and unconfirmed ice still ask for review. `season reopen-planning` turns all of this off again.

Event classification provenance is derived from the event title (`configured` when an explicit rule matched, `club_default` when the club declared its whole calendar club-controlled, otherwise `unclassified`). An unclassified title is an *ambiguous fact*, not a verdict: hard verification still treats it as occupied (it is never assumed free), but `planning_problem.unclassified_calendar_events` exposes it to the controller separately from a configured booking (the serialized busy-interval contract itself is unchanged). The controller may then explore a single inferred `movable_busy` interpretation through the ordinary validated repair flow -- `host_placement_repair` offers an `interpret_calendar_event_as_movable` option, and applying it records the interpretation as a `calendar_interpretations` overlay on the *candidate*. The Stage 2 source calendar is never mutated, only a title no rule classifies can be reinterpreted (a configured `fixed_busy` booking never can), and `verify_candidate` re-applies the overlay so the placement is still a host-confirmation-gated `movable_busy` allocation. The evidence bundle records the inferred interpretation (`calendar_interpretations_used`, raw event title plus concise reason) so the audit can tell it apart from a configured or confirmed-free fact. Deterministic known-fixed allocations (for example Sandefjord's weekend block) are configured `fixed_busy` so they can never be reinterpreted.

For a promoted season, a host may later confirm that one raw scraped busy event is the actual booking for one canonical RVV tournament even when the event title is semantic rather than an exact tournament id. That is represented as a durable `calendar_booking_associations` overlay in `decisions.json` (`calendar-event fingerprint -> tournament id`), not by editing Stage 2/source evidence and not by adding broad title regexes. `season calendar-booking-candidates` deterministically narrows usable observed events by host/date/overlapping interval and scheduled canonical tournament facts, including authentic positive evidence from partially covered sources while excluding unusable fabricated/untrusted evidence; the active harness/operator owns the semantic selection. `season confirm-calendar-booking` binds one sufficiently identified host event to one canonical tournament, aligns canonical date/start and records the event's actual booked duration before validating the association, so a stale planned interval is never used as a rejection threshold; the prior planned interval and any playing-time/governing-duration feasibility concern stay as separate audited follow-up. The event-authoritative occupancy is written through the canonical per-tournament override decision owner, so the active duration map always keeps a replayable provenance chain. The command then projects the association into the verifier so the event is ignored only for that associated tournament, and reuses ordinary approval/placement-lock semantics. Participant editability is unchanged: the command never creates a participants lock, and it keeps an existing one while that lock still covers the current roster (the result and history record the outcome under `participants_lock`). The same event remains a fixed busy conflict for every other tournament. Projection revalidates active associations against current event, tournament host/arena/date/start facts and the recomputed canonical occupied interval, and fails closed: stale evidence remains visible through `calendar-booking-findings`/`season findings`, but it no longer suppresses a calendar conflict. One scraped event fingerprint may have only one active tournament association; deliberate rebinding first releases the old association with `season release-calendar-booking` so the history remains auditable. A tournament whose booking cannot be resolved from any scraped calendar (blocked/empty source, generic overlap, or a club statement not reflected in the public calendar) is instead recorded with `season booking-set` as a durable manual assertion in `manual_booking_assertions`: revision-bound to the canonical occupied interval, typed by `authority=manual_club_confirmation` rather than a fabricated event fingerprint, projected as `manually_booked`/`manually_not_booked`, and never overwritten by a later reconcile/refresh. A deliberately accepted per-tournament interpretation of a club-wide statement carries `source_scope=club_wide_interpretation` with the real source reference and projects as `authority=manual_club_confirmation_interpretation`. A positive confirmation requires a traceable source reference or rationale. When that source states a concrete date/start/end, the manual assertion path uses the same authoritative interval writer as calendar-event confirmation: canonical date/start/effective duration are updated atomically, the prior interval is retained in history, below-floor format/governing concerns remain visible as booking feasibility warnings, and exported start/end cannot diverge from the accepted booked interval. Malformed/zero-length/reversed same-day windows are rejected (no overnight handling), and a later material canonical change stales the assertion; re-confirming the new slot with fresh provenance replaces it while retaining the old record as superseded audit history, and `season booking-clear` revokes an incorrect assertion without touching the schedule. Canonical cancellation ends the tournament's operative booking authority, not the venue's. Whenever an accepted change newly cancels a tournament (batch `cancel` or `team_retirement`), every still-`active` manual booking assertion and calendar association of that tournament moves to `superseded` with `supersede_reason=tournament_cancelled` and the operation that cancelled it, in the same atomic decisions write. Records keep their note, reference and history, and the raw calendar event is never edited, so a retained ice event still blocks other tournaments. A replay finds nothing left to release, and a cancelled tournament projects as no longer manually booked.

### Change checklist for agents

When implementing or modifying a scheduling rule:

1. identify its authoritative deterministic owner before editing code;
2. implement reusable facts/math below planner/CLI/rendering layers;
3. make every candidate/mutation path consume or re-check the same rule;
4. expose legal repairs through validated repository actions instead of ad-hoc planner or harness logic;
5. preserve canonical IDs, provenance, approvals and locks when applying changes;
6. derive rules/report/export output from the final authoritative state rather than cached/stale intermediate evidence;
7. add regression coverage at the domain/verifier boundary and, when relevant, the mutation path that previously allowed the invariant to drift.

If a proposed fix only changes a baseline generator, one optimizer, one renderer, or one harness prompt for a rule that must survive later changes, the fix is incomplete.

## Harness boundary

Claude, ChatGPT, Codex, Pi and future interactive agents all consume the same shared repository instructions and command procedures:

```text
AGENTS.md
  ↓
.agents/skills/rvv/SKILL.md
  ↓
.agents/commands/rvv-miniputt/<command>.md
  ↓
scripts/rvv-miniputt ...
  ↓
repository DecisionContext/result
  ↓
active harness chooses one declared action
```

There is no RVV-specific Pi scheduler/audit/scraper implementation. Harness-local code may exist only when a transport/UI capability truly cannot be expressed through the shared repository command surface, and it must remain thin.

Each interactive harness registers the same single operator entry point (`operate`) as a thin adapter: Claude Code, Codex, ChatGPT and OpenCode use command files under their harness directory, and Pi uses the prompt template `.pi/prompts/rvv-miniputt-operate.md` (Pi derives the `/rvv-miniputt-operate` command name from the filename). The adapters carry the complete operator request into the shared procedure and own no scheduling, source-validity, audit or publication policy; `tests/test_skill_ownership.py` guards that parity. Before that shared procedure loads further workflow guidance or invokes a repository-owned operation, `scripts/operate-preflight.py` fetches `origin/main`, fast-forwards only a tracked-clean non-diverged local `main`, and reports the exact workflow commit and a stable `reason_code` from the backend-neutral readiness contract ([ADR 0009](adr/0009-planning-io-ports-and-backend-neutral-readiness.md)); a non-Git installation reports the same contract from its own check. Tracked/index changes, divergence, or non-main checkouts fail closed without branch switching, stashing, resetting, reverting, or cleaning. The one exception is verified `season export` freshness bookkeeping (#1041): when every dirty tracked path is exactly the export markers in `season/<id>/{schedule,season,change-log,decisions/operations,decisions/history}` (checked field by field against `HEAD` by `tournament_scheduler/infrastructure/canonical_season_export_bookkeeping.py`, with nothing staged and `HEAD` equal to `origin/main`), the gate reports `READY` with the distinct reason `ready_export_bookkeeping` and names the paths; unrelated untracked artifacts survive, and Git itself refuses an update that would overwrite one.

Browser-assisted source recovery is not tied to a particular harness. A browser-capable session may perform navigation/extraction and then hand recovered data back through repository `recovery-inject` / `scrape-merge`; repository validation determines whether it becomes trusted evidence.

Generic personal agent frameworks/tooling stay outside this repository.

## Canonical-season boundary

All promoted-season writes go through one explicit lifecycle. The
infrastructure-only `CanonicalSeasonStore`
(`tournament_scheduler/infrastructure/canonical_season_store.py`) owns the two
durable files and installs them together as one staged directory swap; the
application `CanonicalSeasonService`
(`tournament_scheduler/application/canonical_season_service.py`) is the stable
public mutation boundary and a delegation facade. The common
load -> mutate -> verify -> reconcile -> history -> write sequence is owned by
`application/canonical_season/lifecycle.py`, the shared canonical
invariants/readers by `application/canonical_season/shared.py`, and each command
family by a focused module under `application/canonical_season/` (baseline,
calendars, constraints, placements, normalization, roster, replacement, batch,
candidates, guest_slots, approvals). Schedule
mutations (`season move`, `season replan`/`apply`, promotion) and decision-only
mutations (`approve`/`unapprove`, participation `accept`/`revoke`) share that
boundary, so a rejected mutation leaves both files untouched and a decision-only
change still advances the effective state revision. `season_state` is a thin
compatibility facade over the store/service.

Two identities are kept distinct:

- `schedule_fingerprint` is the tournament-content identity;
- `canonical_state_revision` (persisted in `decisions.json`) additionally covers
decisions, participation acceptances, accepted-change protections, typed
request constraints and the promoted verification/problem context. Findings,
repair options and applies bind to it, so a decision change (including
recording a new request constraint) invalidates options generated before it
even though the schedule did not change. Participation acceptance identity
includes `age_group`
(`participation_acceptance:<club>:<label>:<age_group>:<scope>`); legacy ids are
migrated explicitly.

Decision history stores bounded provenance, not repeated whole-season evidence.
A `season move` records a concise, immutable entry (`canonical_history_summary`)
-- event/actor/timestamp, tournament id, before/after placement, canonical
revision and fingerprints, request/note, a `verification_summary` (verifier
`ok`, bounded per-list counts, tournament-scoped finding ids, and a content hash
of the full result) and a summarized operational-acceptability verdict -- rather
than embedding the full `verify_candidate` result, which is whole-season
repeated evidence and once dominated `decisions.json`. The exact full result
stays in the immediate dry-run/CLI response. When complete per-move evidence
must be retained, it is stored in a durable, content-addressed archive under
`season/<season>/evidence/` (`canonical_evidence_archive`). The shared archive
file holds only the hash-bound verification result; event-specific provenance
(tournament id, canonical revision and event time) lives on each referencing
event's `evidence_ref`, so two events carrying identical proof each keep their
own identity. A reader verifies the stored result against its content hash; a
missing/invalid referenced archive fails closed rather than being treated as
verified. The archive is immutable (create-once), so the store's directory swap
carries it forward by hardlink rather than re-copying it on every mutation, and
the swap is crash-durable (staged contents and directory entries are fsynced;
an interrupted swap is recovered from the backup on the next write). Read-time
recovery takes the same exclusive per-season-directory lock as the writer's
swap, so a reader that lands in the brief window between the two renames waits
for the writer instead of restoring the backup from underneath it; a writer that
crashed mid-swap has already released the lock, so its backup is still recovered
on the next read or write. Once the install rename has happened the new state is
committed, so a failure of the post-install directory fsync is reported as a
committed-write durability error (`CanonicalCommitDurabilityError`) rather than
an ambiguous rolled-back failure; a failure to remove the previous-state backup
afterward is explicitly non-fatal (a retained backup is never restored while the
active directory exists and is removed by the next write). A full snapshot load
reads all three canonical files under one lock acquisition, so a writer never
tears it into a mix of old and new. Existing oversized history is migrated
deliberately and idempotently by `season compact-history` (explicit `--dry-run`
to preview or `--apply` to commit); compaction always retains the full evidence
in the archive and there is no drop-evidence path. The narrow transform applies
only to historical `move` events (the only event type that embedded the
oversized result) and extracts *only* the oversized `verification_result`; every
other event field, including the full
operational-acceptability verdict, is preserved verbatim, and any other event
type carrying a `verification_result` is refused as an unexpected shape rather
than silently transformed. Compaction commits
through a dedicated history-only boundary that refuses a pending semantic
migration (legacy participation-acceptance ids) and preserves the stored
canonical-state revision exactly, and it asserts that identity after the commit.
Before any mutation
the complete original `decisions.json` is backed up byte-for-byte into a
content-addressed, checksum-verified archive with a migration manifest under
`season/<season>/evidence/backup/` (`canonical_compaction_backup`), so the
migration is reversible and auditable; a failed swap leaves the original state
intact and the backup is never duplicated on an idempotent re-run. Compaction
preserves every replay-critical event in order and asserts the canonical
revision, schedule fingerprint, full semantic projection and (for sealed
seasons) published-baseline replay/reconciliation are unchanged before
committing. `season inventory` is a read-only size/shape report
of `season/`, `export/` and `.pipeline/` and reports cleanup eligibility only
through the conservative superseded-export manifest, never by age.

Verifier-derived plan projections have one owner,
`plan_derived_state.reconcile_plan_derived_state`. Every canonical write and the
Stage 4 renderer call it, so hosting coverage/imbalance and repair logs,
`publication_readiness`, `unresolved_external_conflicts`,
`unresolved_participation_shortfalls`, the `participation_club_pools`
aggregate-classification projection and the operator-waiver audit rows are
re-derived from the same verify result that owns the rule and cannot contradict
it. It only overwrites facts the authoritative source actually carries (a
partial fixture never clears real plan data) and leaves planner-time facts that
cannot be reconstructed from the tournaments (for example
`unresolved_tournament_placements`) untouched.

Participation shortfalls are verified per team but counted per club, age group and
period. `participation.shortages` owns that grouping, and readiness, the audit
overview, `season findings` and the rules page all count with it. A shortage that
is `proven_infeasible` or `operator_accepted` is reported as settled information
and does not block publication. `avoidable` and `bounded_search_exhausted`
shortages still require review, because an exhausted search is not proof. The team
rows remain available as detail.

Once a verified schedule is promoted, normal planning becomes baseline-aware:

- durable tournament IDs survive ordinary moves/rehosting/participant edits;
- approved placement/participant locks are hard-preserve constraints;
- unapproved schedule changes receive weighted change-cost pressure to minimize churn;
- `season move` handles targeted changes;
- `season shortage-candidates --season <season> [--club <club>] [--age-group <group>] [--after <date>] [--json]`
- `season extra-tournament-candidates --season <season> [--age-group <group>] [--host <club>] [--output <file>] [--json]`
  proposes extra tournaments when the existing ones have too few places. `placement/extra_tournaments.py`
  collects the facts without a solver, `placement/extra_tournaments_cpsat.py` chooses host, day, start time
  and teams together, and the canonical batch dry-run judges the result (`canonical_season.extra_tournament_search`).
  The proposal is a `canonical-scenario/1` document of `add_tournament` operations; the command never writes.
- `season slot-candidates --season <season> --tournament-id <id> [--json]`
  is the read-only rules-first alternative-slot projection (`canonical_season.slot_search`).
  It reports every weekend calendar gap in the promoted problem's date range,
  including short and rule-rejected gaps, with per-source freshness from the
  shared `booking.evidence_freshness` owner (missing/future timestamps stay
  unknown), effective calendar evidence and every blocking rule reason.
  `--window-start` / `--window-end` bound the daily horizon (default 08:00–20:00;
  these are search bounds, not inferred arena opening hours). It evaluates the
  gap start and original start when it fits, not every possible start minute.
  Days before `--as-of` (default today) have been played and are not evaluated;
  `season move-candidates` applies the same cutoff.
  Repeat `--host 'Club=Arena'` to include other hosts without silently transferring
  responsibility. Evidence is host-scoped, not arena-specific; conflicting
  requests for one host and arenas belonging to a different known club are
  rejected. Enumeration is explicitly non-exhaustive, capped at 150 evaluations
  with unevaluated combinations disclosed; even an empty result does not prove
  that no alternative exists. Feasible slots are ranked by same host, distance from original
  date, then distance from original start, with deterministic ties, and carry
  affected-team/tournament consequences (rejected slots do not). Locked tournaments are evaluated in
  memory and labelled as requiring unapproval before application. Calendar gaps
  alone never imply availability: `booking.calendar_date_support.date_support`
  delegates trust/coverage to `assessment_sources` and
  `assessment_candidates.source_supports_negative_absence`; missing, untrusted
  and uncovered dates remain diagnostic rejections. The existing move verifier,
  eligibility and `move_gates.evaluate_move_gates` (via the compact move summary)
  own move verdicts. Shared move evaluation collects cross-half preconditions
  without granting apply permission; `slot_verdict` combines those move verdicts
  with discovery blockers, preserving the original move verdict separately.
  Consequences reuse that evaluated candidate without a second verification.
  Refreshed promoted evidence and active decision overlays are read through
  `_resolve_plan_problem` from one pinned snapshot; `slot_snapshot.assert_unchanged`
  checks both canonical revision and the full effective-input token before return.
  Discovery never refreshes sources, changes canonical state, invokes planning
  search or applies a candidate;
- `season replan` + `season diff` + `season apply` handles bounded refinement;
- `season constraints` / `season add-constraint` / `season release-constraint`
  owns durable typed **request constraints** (a team unavailable on a date or
  inclusive range, a minimum gap between a team's tournaments, opponent
  avoidance within a date range). They live in `decisions.json`, participate in
  the canonical-state revision, and are enforced by `request_constraints` (the
  planner-independent verifier) at every schedule-changing canonical
  application boundary until explicitly released. The boundary comparison is
  baseline-aware: a violation that already exists unchanged in the promoted
  plan is visible debt and does not veto an unrelated change, while a newly
  introduced or worsened violation is still refused. Recording one is a
  decision-only write deliberately allowed while the current plan still
  violates it; the derived `satisfied`/`violations` report is recomputed from
  the current plan rather than stored, so a later change can satisfy the same
  active constraint without rewriting its record. Granular change protections
  still guard the exact result of one accepted mutation; the semantic request
  remains authoritative above them;
- accepted **canonical exceptions** (a source-confirmed booking interval below
  the governing floor) are owned by `canonical_exception_policy`, which
  separates the rule-engine facts from mutation admissibility: the exact
  accepted interval stays visible in findings/audit/export as a durable
  follow-up finding and does not block an unrelated maintenance change, while a
  changed interval/arena/authority, a new below-floor placement, a real
  overlap, an actual playing shortfall or a stale/wrong source stays hard. The
  same owner classifies a candidate's hard violations against the promoted
  baseline (`resolved`/`unchanged_accepted`/`unchanged_unaccepted`/`introduced`/
  `worsened`/`materially_modified`) so direct mutation, dry-run, repair
  adoption, confirmation/reconciliation and bounded search report identical
  structured evidence. Unchanged *unaccepted* legacy debt is never silently
  approved and remains blocking;
- `season approve` / `season unapprove` owns the approval lifecycle; an approval verifies the promoted plan against the same overlay-resolved canonical problem as findings/export (accepted booking associations, manual assertions, ice-time overrides, date/participation overlays) and the same `canonical_exception_policy` classifier, so an exact accepted short booking is approvable while an unaccepted below-floor interval stays hard;
- changed approval fingerprints become `stale_approval` and require explicit reapproval; a placement approval is scoped to its placement (a verified roster-only change leaves it current) while a participant-locked approval also tracks the roster/game structure;
- `season export` projects the exact current canonical revision before audit/publication and, on success, clears the revision-bound "fresh export required" marker that a calendar refresh or config reconciliation set (a later canonical mutation re-arms it). The clearing is decision-only export provenance, never a schedule mutation, so published-baseline replay treats a `mark_export_fresh` history event as a no-op, and it is idempotent: re-exporting the same revision appends no duplicate history and does not churn canonical state. An export whose snapshot is overtaken by a newer canonical revision is recorded as a failed stage with its artifacts retained for diagnosis, never as a publishable success.

## Microsoft 365 boundary

Use Microsoft 365 for intake and lightweight integration: Forms submission, registration-code validation, reviewed SharePoint storage, notifications and controlled exports. Keep planning, verification and publication logic in tested repository code rather than duplicating it in Power Automate.

## Publication boundary

GitHub Pages is a static publication target, not the planning system of record. Publication:

1. starts from an already generated/reviewed export snapshot representing the intended canonical revision;
2. creates a separate allowlisted public bundle;
3. checks/redacts/blocklists sensitive/internal content;
4. requires explicit public-write approval;
5. updates Pages and verifies the result.

Spond exports and per-club review packets remain private/review artifacts unless deliberately distributed separately. WordPress is the editorial/navigation layer and should link/embed generated Pages output rather than copy schedules by hand.

The publication guard compares the export and canonical state through one versioned full operational tournament projection (stable id, age group, placement, roster identity, canonical occupancy duration/end, cancellation and guest-reservation facts) owned by `publication/projection_guard`. It reports field-level differences and fails closed on an unknown/incomplete projection schema, so a published booking/timetable fact can never be treated as unchanged merely because placement/participants match. The current-state side of that comparison is the revision-bound **effective** operational projection (`publication.baseline.effective_projection_from_canonical_schedule`): the promoted verification problem with the live canonical decision overlays projected in through the one shared overlay facade, exactly as the canonical export path uses it. A schedule-only projection would report an accepted per-tournament ice-time override as stale export drift. The historical baseline is never recomputed with current overlays. A legacy published baseline that predates the versioned projection is backfilled read-only from the historically authoritative canonical schedule at its recorded publication revision; the immutable baseline record is never rewritten and no historical duration or status is invented.

Sealed reconciliation stays a distinct check that replays only authorized schedule mutations. A current active per-tournament ice-time override is applied to the reconciled projection as a decision-backed occupancy change and reported with before/after duration provenance, rather than being silently ignored or failing as unexplained drift; a release event restores the recorded age-group default.

Replacing the public snapshot of a sealed season is owned by `pipeline/publication_lifecycle` and `publication/evidence`. The new immutable baseline links the publication it replaced and records the exact stable-id republish delta plus separately-reported approval/booking/protection changes; the before/after record is retained under `season/<season>/evidence/publications/<publication_id>/`. Before replacing `/latest/` the boundary verifies the previous bundle is retained behind an immutable Pages reference (`run_id` / commit / bundle fingerprint) and that its `/runs/<run_id>/` snapshot exists, so rollback stays reachable. A legacy baseline without such a reference fails closed and is backfilled with `season seal-published`; the shared agent procedure is `.agents/commands/rvv-miniputt/republish.md`.

## Generated data

Generated checkpoints, exports, reports, visualizations and evidence are not maintained documentation. Keep them under runtime/export/test/CI locations; promote only durable conclusions into current docs or ADRs.
