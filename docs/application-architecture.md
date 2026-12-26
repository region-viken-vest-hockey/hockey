# RVV Miniputt application architecture

This document defines the current application-layer dependency rules. It is intentionally structural; operational policy belongs in `.agents/skills/rvv/SKILL.md`, while the higher-level ownership boundary is documented in ADR 0002. For system/data flow, rule semantics, search/Pareto decisions and promoted-season authority, use the focused [planning and decision diagrams](architecture/planning-model.md); do not duplicate those semantics in a dependency diagram.

## Reconciliation application boundary (target contract)

[ADR 0005](adr/0005-reconciliation-is-not-planning.md) governs #504. Reconciliation is a distinct use case from candidate planning: share deterministic facts and hard-rule calculations, but do not make planning verification depend on provisional booking assertions or introduce a second evidence/verifier engine. Retain rejected authoritative evidence separately from committing an invalid active placement. The canonical application/store remains the only mutation authority. One revision-bound effective canonical projection must serve verification, findings, audit, export and publication; adapters must not reconstruct partial overlays. This describes required direction, not verified current implementation.

## Dependency rules

The dependency direction is:

```text
interfaces/adapters (CLI, harnesses, GitHub Actions, HTTP/UI)
        ↓
application use cases and DTOs
        ↓
domain policy + injectable ports
        ↓
infrastructure implementations (filesystem, git/Pages, network, keyring)
```

Rules:

1. Adapters own parsing, rendering, environment integration, and exit-code mapping. They do not duplicate orchestration or business rules.
2. Application modules expose typed use cases/results rather than terminal output, HTTP responses, subprocess behavior, or harness-specific objects.
3. **Application modules must not import** transport/rendering modules such as `tournament_scheduler.cli`, desktop/UI adapters, Rich rendering, or harness code.
4. Deterministic business rules and validation live below the adapter layer. Contextual soft judgment is exposed through decision contexts/actions rather than embedded independently in each adapter.
5. Filesystem, git, network, browser, and secret-store operations should sit behind explicit infrastructure boundaries where practical so application behavior remains testable.
6. New behavior needed by more than one adapter should first become a repository/application capability; adapters then expose that capability rather than shelling out to each other.

Architecture tests enforce the important forbidden-import boundaries. Extend those tests when a new adapter or application package creates another dependency edge that could accidentally reverse the direction above.

## I/O ports

Backend-specific I/O (canonical store, calendar/ice-time sources, export bundles, publication destinations, session readiness) is reached through the versioned, stdlib-only contracts in `tournament_scheduler/application/ports/`, decided in [ADR 0009](adr/0009-planning-io-ports-and-backend-neutral-readiness.md) and inventoried in [`architecture/io-dependency-map.md`](architecture/io-dependency-map.md). The domain packages may not import subprocess, HTTP, browser, CLI or Git-adapter modules or call `cwd`, and the application layer has one reviewed adapter edge that may only shrink (`tests/test_io_coupling_guard.py`). Ports are contracts, not a plugin framework.

## Local operate API (`tournament_scheduler/local_api/`)

An interface adapter (#951) that starts a loopback-only local application and exposes a versioned, typed API (`/api/v1`) over the existing canonical use cases. It owns transport and security only: Host/Origin allowlists, a one-time bootstrap token (URL fragment, exchanged for an HttpOnly SameSite=Strict session), per-session CSRF on every state-changing request, no CORS, bounded bodies, single-instance `flock` per workspace and clean shutdown. Remote binding is refused by default and the dynamic port is bound before the Host allowlist is armed.

- Reads (capabilities, readiness, season/tournament inspection, source-neutral ice-time snapshots) and previews call `CanonicalSeasonService`; previews are its own `dry_run` and bind a proposal to the canonical revision and the ice-time evidence revision.
- One intent ingress (`OperatorIntent`: text, a structured calendar/roster gesture, or a `change_set` of up to ten changes that are previewed, confirmed and written as one) validates before routing, is idempotent per `request_id`, and returns `proposal_pending | previewed | review_required | blocked | stale | applied`. Only the separate human-confirmed `proposals/{id}/apply` endpoint writes (digest confirmation, single use, compare-and-swap on the previewed revision); a manual ice-time edit changes evidence only and stales affected proposals.
- AI seams: `tools.ToolRegistry` is a strict inspect/search/preview/plan allowlist (no shell/Git/file/network/apply/approve/publish). `lookups.py` adds the read-only queries `constraints`, `booking_status`, `change_history`, `move_candidates`, `replacement_candidates` and `shortage_candidates` (rule-checked roster changes for teams with too few tournaments), which also work on a sealed season. `change_preview.py` checks one or several changes together (move, swap, add, replace or remove a team, cancel, restore) with the canonical batch dry-run; it never writes, so it also works on a sealed season. The `change_set` gesture uses the same preview, and the apply endpoint writes it through the canonical batch operation, bound to the reviewed revision and scenario token. `request_preview` shows which tournaments a new club request would affect, before anyone records it. A refusal names the wrong argument or the reason, and what to do next. `tools.IntentRouterPort` is the contract for the #965 provider and #966 router. Neither is implemented here; without a router, text intents fail closed with `review_required` while inspection keeps working.
- `readiness.py` implements the backend-neutral readiness port for a Git-free local workspace (contract, schema/revision, writer lock, evidence, publication state) and for the legacy `operate-preflight`; both fail closed to `REVIEW_REQUIRED`.
- Proposals follow one state machine inside `ProposalBook` (pending -> applying -> applied | stale | recovery_required; pending -> superseded | cancelled); after the commit boundary only the service's typed pre-write rejections (`CanonicalRevisionConflictError`, `WriteBlockedError`, and `ReviewedScenarioChangedError` for a change set) may stale/release a proposal and every other failure is terminal `recovery_required` (an unchanged revision is not proof of no write); cancellation and completion share one atomic boundary (`JobContext.try_commit`, cancel after registration is "too late"); evicted request ids are tombstoned (`request_id_expired`); and a replaced proposal never becomes pending again. Preview, evidence-revision capture and registration run under the same gate as evidence edits and commits. Configured ice-time evidence that is stale or unreadable (or absent when required) makes readiness `REVIEW_REQUIRED` and writability false.
- Long work runs in `jobs.JobManager`: bounded, cancellable, with phase/progress/error/cost.

Application and domain modules must not import `local_api` (`tests/test_local_api_boundaries.py`).

## Current application surface

The application layer includes typed decision/operator capabilities used by the CLI and harnesses, including durable operator-state operations and the `DecisionContext` / `DecisionAction` boundary. Promoted canonical-season state is mutated by `application/canonical_season_service.CanonicalSeasonService`, a stable application facade over the one shared load -> mutate -> verify -> reconcile -> history -> canonical-revision -> atomic-write lifecycle. That lifecycle, plus the shared canonical invariants/readers, lives in the focused package `application/canonical_season/` (`lifecycle.py`, `shared.py`), and each command family has its own cohesive module or package (`baseline.py`, `calendars/`, `constraints.py`, `placements.py`, `normalization.py`, `roster.py`, `replacement.py`, `replacement_search.py`, `batch.py`, `candidates.py`, `guest_slots.py`, `approvals.py`, `inspection.py`). `inspection.py` owns compact read-only domain projections (one tournament/roster/status and filtered constraints), while `replacement_search.py` owns registered replacement-pair discovery and lexicographic booked-reality ranking. The search invokes the same replacement dry-run gate as apply, consumes canonical participation/booking/consequence owners, marks incomplete booking coverage provisional, and never applies its best candidate. Together these `canonical_read` capabilities let operational investigation consume repository semantics instead of raw artifact parsing and never mutate canonical state. The compact published-season navigation map lives close to that code in `application/production_capabilities.py`: it maps ordinary production tasks (booking, calendar evidence, participant edits, request constraints, placement, cancellation, canonical export, semantic audit, publication lifecycle state and publication) to their authoritative public boundary, focused implementation owner, invariants and tests. Canonical mutations, including publication lifecycle seal/reopen state changes, use `CanonicalSeasonService`; export, audit and Pages publication declare separate explicit boundaries and are not forced through the mutation facade merely for architectural uniformity. The map is metadata-only navigation, not a second rule or verifier implementation. Deterministic feasibility and hard validity remain owned by repository solver/verifier contracts; semantic audit consumes repository-produced evidence as a residual safety net and cannot override those results. The calendar package keeps compatibility exports in `calendars/__init__.py` while splitting source policy, refresh, assessment, reconciliation, event associations, manual assertions and club-wide source records into focused use-case modules behind the same `CanonicalSeasonService` facade. The facade delegates to exactly one implementation per command and callers never import the internal modules directly; `infrastructure/canonical_season_store.CanonicalSeasonStore` remains the sole persistence owner and `season_state` a thin compatibility facade rather than a second mutation implementation. Interactive Stage 3 has its own typed, versioned state machine in `application/stage3_session.py` (the `Stage3Session` object), `application/stage3_session_store.py` (the single read/write repository, including shared-host and arena sub-decision state and the legacy compatibility projection) and `application/stage3_controller.py` (explicit revision-bound transitions over deterministic domain capabilities). The audit → convergence → re-audit outer loop is persisted on the same session through `application/audit_lifecycle.py`, whose phase vocabulary/value object live in `pipeline/audit_workflow.py` (the pipeline layer reads it but never owns the transition), so a harness cannot treat its own `REVIEW_REQUIRED` conclusion as a terminal run result. The deterministic domain operations those transitions invoke are supplied by the CLI-side adapter `cli/pipeline_orchestrator/stage3_capabilities.InteractiveStage3Capabilities` (shared-host recording, arena/local repair application, candidate selection); the CLI helpers in `cli/pipeline_orchestrator/interactive_state_io.py` are a thin facade over the store and `run_command_interactive.py` only transports/render actions and results rather than owning transition bodies. The exact set of functions will evolve; this document defines the dependency rule rather than maintaining a duplicate function inventory.

The repository CLI remains a supported adapter and command surface. It may render human-readable Norwegian text or JSON, but policy shared with other harnesses should live in the application/domain layer or shared RVV runbook as appropriate. Argument parsing is transport-only: `cli/args.py` composes the top-level command groups and `cli/parsers/` holds one owner module per command family (for example `season_*.py` for season maintenance, `plan_*.py` for plan verification and decisions, `operator_*.py` for the operator entry point). Find a command's parser in its family module, and keep application behavior out of those modules.

## Example: adding a cross-adapter capability

Suppose operators need a new “show publication status” capability:

1. Define a typed application request/result such as `PublicationStatusRequest` / `PublicationStatus`.
2. Implement an application use case that returns the typed result and keeps external I/O behind explicit infrastructure calls/ports.
3. Add application tests for the behavior without depending on a terminal, browser, or real Git remote.
4. Wire the CLI, harnesses, or UI adapters to the same capability.
5. Keep adapter-specific rendering and argument parsing in the adapter only.

This keeps one implementation of the behavior while allowing multiple operator surfaces.
