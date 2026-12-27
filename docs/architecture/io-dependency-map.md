# Planning I/O dependency map

Current Git/path/transport assumptions, grouped by the five kinds of I/O, with the authoritative owner of each and the port that will replace the coupling. This is the maintained inventory behind [ADR 0009](../adr/0009-planning-io-ports-and-backend-neutral-readiness.md). It maps ownership; it adds no behavior. Contracts live in [`tournament_scheduler/application/ports/`](../../tournament_scheduler/application/ports/), and [`tests/test_io_coupling_guard.py`](../../tests/test_io_coupling_guard.py) enforces that core code gains no new coupling.

Method: import/AST and path-literal search over `tournament_scheduler/`, `scripts/`, `.github/workflows/` and the `operate` procedures. Re-run the guard test rather than trusting a count here.

## Enforced facts

- The domain packages (`rules`, `planning`, `participation`, `placement`, `repair`, `season`, `booking`, `hosting`, `scoring`, `stage3`, `shape`, `models*.py`) import no subprocess, HTTP, browser, CLI or Git-adapter module and never call `Path.cwd()`/`os.getcwd()`.
- The application layer has exactly one reviewed edge into an I/O adapter (`calendars/source_policy.py` -> the code-owned source facts in `pipeline.scraper_strategies` and `pipeline.source_capability`). It also never calls `cwd`.
- Default roots such as `DEFAULT_SEASON_ROOT = "season"` and the `RVV_CANONICAL_SEASON_ROOT` / `RVV_MINIPUTT_DATA_DIR` overrides already make the data location injectable. `distribution.prepare_working_root` still changes the process cwd so that relative `export/` and `.pipeline/` resolve; that is a transport convenience, not a contract.

## 1. Input facts and configuration

| Assumption | Where | Owner | Target |
|---|---|---|---|
| `input.xlsx` sheets `Aldersgrupper`, `Innstillinger`, `Kilder`, `Datopreferanser`, `Lag` | `pipeline/input_workbook.py`, `pipeline/stage1_config.py`, `cli/parsers/operator_run.py` (default path) | input normalization | Normalized season/problem DTO (#958); workbook becomes one adapter |
| Registrations via SharePoint/Power Automate or an imported CSV file into the `Lag` sheet | `intake/registrations.py`, `intake/registration_source.py`, `intake/registration_import.py`, `pipeline/registration_sync.py`, `sharepoint-*` workflows | intake | Normalized participant input (#958) |
| Cwd-relative default paths in CLI defaults | `cli/parsers/*`, `tools/calendar_compare.py` | CLI transport | Resolved by the adapter, passed in |

## 2. Source and evidence acquisition and trust

| Assumption | Where | Owner | Target |
|---|---|---|---|
| Live scrapers (requests/Playwright) per booking system | `pipeline/scraper_*.py`, `data_sources/` | scraper adapters | `IceTimeSourcePort` live adapter (#968); per-club Outlook/BookUp/iCal bound by `infrastructure/ice_time/club_sources.py` (#978) |
| Hand-entered ice times (`ice_time/*.json`) | `pipeline/manual_ice_time_source.py`, `pipeline/manual_ice_time_entry.py`; conversion to busy time in `application/ice_time_sources/daily_ice_time.py` | source normalization | Allocation windows (a) from the manual adapter |
| Fixed allocation from the `Kilder` sheet | `pipeline/fixed_allocation_source.py` | source normalization | Allocation windows (a) from a manual/file adapter (#968) |
| Calendar events, coverage, bookings | `booking/calendar_evidence.py`, `booking/calendar_bookings.py` | booking domain | Observed events/coverage (b) and assertions (c), kept distinct |
| Source health and fabricated-interval detection | `pipeline/source_health.py`, `pipeline/source_integrity.py` | evidence owner | Unchanged; consumed through typed coverage |

## 3. Revisioned canonical state

| Assumption | Where | Owner | Target |
|---|---|---|---|
| `season/<season>/schedule.json` + `decisions.json`, atomic directory swap, advisory lock | `infrastructure/canonical_season_store.py` and `canonical_season_*` | `CanonicalSeasonStore` | `CanonicalStorePort` (reference adapter, unchanged); local workspace adapter (#959) |
| Revision CAS | `CanonicalRevisionConflictError`, `expected_revision` | store | `PortError(REVISION_CONFLICT)` mapping |
| Revision history resolved from `revisions/` and `git rev-list` | `infrastructure/canonical_revision_history.py` (subprocess, `Path.cwd()`) | revision history | `RevisionHistoryPort`; Git lookup stays a legacy adapter |
| Season checkout freshness, `origin/main`, commit and push | `infrastructure/repository_sync/`, `scripts/operate-preflight.py`, `make handover` | repository sync | Backend-neutral readiness (`ReadinessReport`); Git is one backend |
| Transient run state in `.pipeline/` | `pipeline/state.py`, `run_manifest.py`, `application/stage3_session_store.py` | run/session stores | Workspace-relative, adapter-resolved |

### Store composition and local readiness

[`CanonicalStorePort`](../../tournament_scheduler/application/ports/store.py)
contains the runtime-checkable aggregate persistence contract, not concrete
adapter imports or factories. `LocalStoreConfig` is reexported there for
compatibility; its stdlib-only owner is `application/ports/store_config.py`.
Explicit adapter construction belongs to
[`infrastructure/store_factory.py`](../../tournament_scheduler/infrastructure/store_factory.py).
`CanonicalSeasonService` preserves the supplied store object and defaults to the
native `CanonicalSeasonStore`; it does not silently change exception boundaries
by wrapping either one. Concrete CAS rejection is catchable as both the native
revision-conflict error and `PortError(REVISION_CONFLICT)`. A committed durability
failure remains a committed durability failure, not a claimed no-write failure.

The local adapter uses `LocalStoreConfig.data_root` as the canonical season root.
Its facade delegates atomic aggregate writes, layout decoding and recovery to
the native writer. Complete adapter history (`.store-history/<season>/`) and
content-verified backups (`.store-backups/<season>/`) live outside the replaceable
season tree and separately from native schedule-only `revisions/` archives.
Backups are fsynced and verified in hidden temporary siblings before atomic
installation; interrupted unpublished siblings are never listed or reused as
final backups, and retry finalizes a previously installed backup's parent fsync.
Restore replaces aggregate/context and their references in one revision-bound
native commit, but retains the immutable live evidence archive, including later
unreferenced entries. A same-path/different-bytes collision refuses the whole
restore before installation; it never overwrites contradictory archive bytes.
Writer leases also live outside the swapped tree. Native swap/recovery uses
`.<season>.lock`; the local adapter additionally uses `.<season>.writer.lock`
for its outer aggregate/metadata lease. These are distinct responsibilities.
`WriterAvailabilityPort.writer_available()` delegates observation to each store
owner; the local adapter observes both locks. Transports never reconstruct lock
filenames or infer authority from the legacy adapter's no-op lease methods. An archive's existence is not
proof of source freshness; those projections retain explicit uncertainty.

`scripts/operate-preflight.py` keeps Git `prepare()`/`render()` and the default
Git CLI behavior. Its local transport is
`python scripts/operate-preflight.py --backend local --root DATA_ROOT --season SEASON --json`.
It requires an existing valid local store manifest and invokes the existing
[`LocalWorkspaceReadiness`](../../tournament_scheduler/local_api/readiness.py)
owner without Git or remote refresh. Missing/corrupt state, writer contention,
unverifiable revision/workflow, stale evidence or failed sealed reconciliation
produce `REVIEW_REQUIRED`; only `READY` carries a workflow version. Before READY,
the inspection rechecks complete aggregate/context, lifecycle, source status plus
source revision identity, and workflow version, not just the recorded canonical
revision. Any observed change refuses readiness. READY remains an instantaneous
observation, never a retained lease, durable mutation token, approval or publication
authorization: a change immediately after the final read can invalidate it.
Existing apply-time readiness/writability, evidence identity, canonical CAS and
domain approval/lifecycle checks independently govern every mutation; neither a
cached READY report nor a fresh revision bypasses them. Focused regressions live in
`tests/test_planning_io_ports.py`, `tests/test_operate_preflight.py` and
`tests/test_local_api_boundaries.py`.

A season moves between stores only by an explicit copy:
`rvv-miniputt season copy-to-store --season SEASON --root season --to DATA_ROOT [--dry-run]`.
It copies schedule, decisions, history, export context and retained evidence, compares every
group of facts and the canonical revision, and names what differs if anything does. It never
writes to the source, refuses a destination that already holds the season, and links nothing:
after the copy the operator chooses which store is maintained. Revisions that exist only in
the Git history of the source are not copied.

## 4. Export formats

| Assumption | Where | Owner | Target |
|---|---|---|---|
| XLSX/HTML/JSON bundle under `export/<id>/` | `pipeline/stage4_export*.py`, `excel/plan_exporter.py`, `html/` | export | `ExportBundle` with content-addressed artifacts (#960) |
| Export parity and freshness gate (reads published bytes with `git`) | `pipeline/export_parity/` | parity owner | Bundle-fingerprint comparison; Git read stays an adapter |
| Spond XLSX | `spond/spond_exporter.py`, `spond_import.py` | export format | One more artifact format |

## 5. Output and publication destinations

| Assumption | Where | Owner | Target |
|---|---|---|---|
| `gh-pages` branch, `latest/`, history | `pipeline/pages_*.py`, `publication/`, `season-publish.yml` | publication | `PublishDestinationPort`; `PublishIntent` bound to a bundle and an explicit authorization (#960) |
| Activity/registration publishing | `pipeline/activity_publish.py`, `activity_publication.py` | activity publication | Same destination port |
| CI/Actions (`ci.yml`, `season-*.yml`) | `.github/workflows/` | CI | Out of scope; Git-backed RVV keeps them |
| Operator/agent startup assumes Git and `gh` | `.agents/commands/rvv-miniputt/{operate,guide,handover}.md` | shared procedures | Readiness contract; Git-backed RVV keeps `make operate-preflight` |

## Season input adapters (#958)

Input facts are normalized behind `SeasonInputPort` (`application/ports/season_input.py`). Adapters live in `tournament_scheduler/input_adapters/`: `WorkbookSeasonInputAdapter` is the compatibility adapter for the RVV `input.xlsx` (`Lag`, `Kilder`, `Aldersgrupper`, `Innstillinger`; its output converts back to the legacy raw config unchanged), and `LocalBundleAdapter` reads a CSV directory or JSON file with no workbook, Git or repo-root path. `pipeline/season_directory.py` gives a CSV directory to Stage 1 through `LocalBundleAdapter`. Both share one normalizer, so `NormalizedSeasonInput.problem_fingerprint()` is identical for equivalent facts. Invalid or ambiguous input raises `SeasonInputError` with every typed `InputDiagnostic`; nothing partial is returned or written.

`application/input_composition.compose_planning_evidence` combines that input with any `IceTimeSourcePort` (adapters owned by #968; none are implemented here). A source error is a `SourceFailure`, absence is confirmed only for complete, fresh coverage, a venue with no offered window is `UNKNOWN` (never free), evidence is consumed as capacity only through `PlanningEvidence.trusted_capacity()` which fails closed (`EvidenceNotReady`) on failed, incomplete or conflicting evidence, evidence from another source or scope is a typed failure, and only operator-supplied `BookingAssertion`s exist — observed events never become assertions. A manual-only region supplies allocations locally with no `Kilder` row, URL or scraper. Alias/default normalization stays with #337 and source trust with #333.
