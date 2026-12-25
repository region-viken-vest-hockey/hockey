# RVV Miniputt: guide

Use this as the internal shared routing guide behind `operate.md`. This is the **shared conversational guide procedure for every agent harness**. It is not a separate operator-facing command; the operator should normally invoke only `operate` and describe the desired outcome in natural language.

After the mandatory readiness gate in `operate.md` (`make operate-preflight` for a Git-backed checkout) reports `READY`, follow `.agents/commands/rvv-miniputt/handover.md` at the start of a new session or after context loss and verify current refs; handover is read-only and grants no mutation or publication authority.

1. Determine which lifecycle the user's goal belongs to:
   - **initial season creation**: `run`, `status`, `logs`, `calendars`, `scrape`, `scrape-llm`, then audit/review and explicit baseline promotion;
   - **refine a reviewed-but-unpromoted candidate**: `stage3 refine` after the semantic audit finds a localized defect (do not promote/reset/rerun just to repair one finding);
   - **promoted-season maintenance**: `season` for promote/status/approvals/approve/unapprove/move/replan/diff/apply/export;
   - **publication**: `publish` only after the exact current exported revision has passed the semantic audit.
2. Prefer the canonical `season` workflow once `season/<season>/schedule.json` exists. Do not treat ordinary club feedback such as booking approval, a requested move, or bounded replanning as a request to regenerate the season from scratch. Before applying a club-requested move or participant change, inspect `season protections` and `season constraints`, and assign a stable `--request-id`; accepted requests are durable constraints, not disposable optimization hints.
3. Ask only for missing arguments that materially affect the command.
4. Load the matching shared procedure from `.agents/commands/rvv-miniputt/` and execute the repository-local command it specifies.
5. When the request or returned evidence names a club, canonicalize the club through the registry and lazy-load only its matching structured profile under `tournament_scheduler/club_profiles/` when present. Apply profile facts before evaluating availability, resource compatibility, booking evidence, reconciliation, or planning/repair candidates. Absence of a profile means generic behavior; never maintain a separate prompt/runbook exception list.
6. Summarize the result and, when useful, suggest the next canonical RVV action.

## Lazy-loaded operation routing

Load only the relevant family, then the required sections of the canonical procedures. A family guide is orchestration guidance, not a new service command or a substitute for `season.md` and repository verification.

| Operator intent | Load first | Compose when needed |
| --- | --- | --- |
| Move, postpone, cancel, add/materialize, repair or swap tournament roster | `tournament-maintenance.md` | `schedule-quality.md`, `booking-management.md`, `governance.md` |
| Club booking confirmation/rejection, source/calendar correction | `booking-management.md` | `booking-reconciliation.md` for evidence freshness, worksheets, missing bookings and source parity; `tournament-maintenance.md`, `season-delivery.md` |
| Team joins, withdraws, renames, guest capacity or roster eligibility | `team-management.md` | `tournament-maintenance.md`, `schedule-quality.md` |
| Verify distribution, compare candidates, preview consequences | `schedule-quality.md` | Relevant mutation family only if execution requested |
| Approve/unapprove, constraints, protections, exception or undo | `governance.md` | Relevant mutation family |
| Season health, reconciliation, export, audit, publish/republish/rollback | `season-delivery.md` | `booking-management.md` for evidence gaps |

For publication/republish, including a failed audit, load `audit-publication.md` alongside `season-delivery.md`. For an already published/sealed season, additionally lazy-load `republish.md`. When an interactive harness is active, that harness owns the semantic audit through `operator audit-context` / selective `audit-evidence` / `audit-submit`; do not spawn the headless `audit-run` backend from the republish helper. Inspect the actual delta and audit evidence instead of escalating unrelated historic debt, and preserve the repository's actual FAIL/INCOMPLETE verdict.

For any schedule mutation with material downstream consequences, load `schedule-quality.md` before selecting/applying the candidate. A proposed change must be previewed without mutation when the operator asks to investigate or compare. A safe reversal is a new verified canonical action, not deletion of history. Do not infer permission for publication, unapproval, regression acceptance or planning reopen.

Typical promoted-season routing:

- reviewed Stage 4 candidate has a localized audit finding and is not promoted yet -> `stage3 refine`, then re-run the semantic audit over the new export;
- schedule accepted for club review/ice booking -> `season promote`;
- inspect the operational schedule/revision -> `season status`;
- investigate one tournament/roster, its relevant request constraints or same-age replacement candidates -> read-only `season inspect tournament|constraints|candidates` (JSON supported); use these repository projections instead of parsing `schedule.json`/`decisions.json` directly, and surface a missing projection as a tooling gap rather than scripting it;
- club confirms ice -> `season approve`;
- booking/change request for an approved tournament -> inspect `season protections` and `season constraints`, assign/reuse a stable request id, `season unapprove`, then `season move --request-id <id>`, then reapprove only after confirmation;
- semantic club request (unavailable date/range, minimum gap, opponent avoidance) that is not an exact placement -> `season add-constraint --request-id <id>` first, then search/choose a legal result that does not introduce or worsen an active constraint; if the request needs an unsupported type, surface that capability gap rather than locking an exact placement;
- improve unresolved/unapproved parts without churning booked tournaments -> `season replan`, inspect `season diff`, then verified `season apply`;
- a candidate is hard-valid but would newly place a tournament on `fixed_busy`/untrusted ice or introduce manual/host-confirmation work -> treat it as **not an acceptable automatic repair** (the repository classifies it and refuses the automatic apply); keep searching for a candidate that does not regress, and only pass the exact `--placement-exception` the refusal or preview prints, with its reason and source, when the operator explicitly decides that exact placement (see `season/tournament-changes.md`);
- a club calendar shows another time than the plan -> the calendar is right: `season follow-calendar --dry-run`, then without it (`season refresh-calendars` runs it too); only its review list needs a decision (`season/calendar-conflicts.md`);
- which placements rest on an operator exception or need review -> read-only `season audit-placements [--json]`; `REVIEW_REQUIRED`/`BLOCKED` is a review list, never a reason to revoke a confirmed booking;
- canonical schedule/decision state changed and the result should be reviewed/published -> `season export`, semantic audit, then `publish`.
- reserve/fill/release external guest capacity -> route through the `season` guest capabilities; for policy-level placement choose among repository-generated guest candidates.
- change tournament participants or make room for a team -> inspect `season protections` and `season constraints`; for "replace team A with team B in this tournament" evaluate `season replace-participant --dry-run --request-id <id>`, for a team dropping out with no same-age replacement evaluate `season remove-participant --dry-run --request-id <id>` (use `--reconcile-withdrawal` only for a genuine season/age-group withdrawal, or one atomic `batch` of `remove_participant` operations across several tournaments), and for a true two-tournament exchange evaluate `season swap-participants --dry-run --request-id <id>`. Require acceptable consequences for all affected teams before applying. Prefer the smallest verified roster/capacity repair before moving an otherwise valid placement or broad replanning.
- a club's own tournaments are clustered and no single move or same-age roster swap is legal -> use the `temporal_clustering` finding with `repair-options`/`search`, which enumerate a bounded `coupled_placement` family (cross-age placement exchange plus same-age roster reselection for a displaced tournament) and commit through `season apply-repair`. Participants never move across age groups; do not conclude the cluster is unavoidable from one bounded search.
- candidate conflicts with an earlier accepted request or an active request constraint -> do **not** auto-release it. First seek another legal candidate. Release only when the newer operator/club request explicitly supersedes the earlier request; record that relationship with `season release-protection`/`season release-constraint --request-id <old-id> --note "superseded by <new-id>"` before applying the replacement change.
- add/remove a registered team or change the season team set -> update the authoritative controlled registration/input through its supported path, then reconcile/replan around the canonical baseline; if no supported operator capability exists, surface that gap rather than editing canonical schedule JSON.

## Next action and review scope

Every operate result ends with one recommended next step derived from the current state, naming the first unmet step: dirty tree or failed preflight (decide commit-via-PR versus restore) -> verification -> PR, CI and merge -> `season export` -> semantic audit -> publication dry-run -> checkpoint PR merged before any further season change -> remaining open findings, source warnings and upcoming tournaments. Phrase it as one question answerable in a word, add a reasonable alternative, and never take a mutating or public step because of a suggestion alone (publication needs explicit operator authorization).

Scope reviews, stale associations and candidate findings to tournaments dated today or later. A past tournament is not actionable; report it at most as ignored historical noise.

Do not call internal stage modules directly and do not define new scheduling/source/publication semantics in a harness-local guide or extension.
