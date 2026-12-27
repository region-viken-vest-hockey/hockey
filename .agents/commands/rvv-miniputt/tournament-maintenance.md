# Tournament maintenance (lazy-loaded)

Load for adding, moving, postponing, cancelling, repairing or changing a tournament roster. Read the relevant sections of `season.md` for the actual canonical command contract; this file orchestrates, never substitutes for repository validation. For calendar/booking claims also load `booking-management.md`; for distribution trade-offs load `schedule-quality.md`.

## Common workflow
Establish lifecycle, canonical revision, tournament identity, approvals/locks, protections, constraints, accepted booking evidence and publication state. Assign a stable request id. Determine whether the operator requests investigation, a proposed change or execution. Preserve previous accepted intent. Use repository dry-runs, findings, revision-bound repair options and bounded search to compare complete candidates before writing. Prefer one atomic final mutation, then check the applied change (see **Verify the applied change**), export and audit as appropriate. Never infer permission to unapprove, accept regressions, reopen planning or publish.

## Move or postpone
For an existing canonical tournament, load `.agents/skills/rvv-move-tournament/SKILL.md` and follow its calendar-first evidence contract before unapproving or mutating. Resolve the registered host/arena source, refresh and prove coverage of the proposed full interval, compare existing RVV bookings and conflicts, and distinguish a free candidate from accepted booking evidence. A failed/incomplete scrape does not mean the calendar does not exist or that ice is free. Reconcile to an authoritative accepted calendar booking's exact interval when present; otherwise keep the replacement pending until actual confirmation. Do not transfer old interval-specific booking evidence to a new placement. After mutation, run scoped publication validation before any authorized publication.
Translate club feedback into the narrowest supported scoped constraint before searching. Host/arena unavailability is not team unavailability or a global date ban. If that scope is unsupported, report the gap and do not claim it is enforced. Compare time changes, dates across the permitted season (including both sides of Christmas), and legal coupled repairs; evaluate exact-interval booking evidence, all affected teams, spacing, temporal balance, hosting and churn. A first hard-valid date is not sufficient. For approved tournaments follow the explicit unapproval and reapproval authority in `season.md`; reapprove only on accepted confirmation.

## Cancel
A tournament that will not be played is cancelled in one step. The first call writes nothing: it shows the teams that lose the tournament and any approval or earlier agreed change that no longer applies, and ends with a short code. Show that to the operator, and repeat the call with the code once they say yes:

```
rvv-miniputt season cancel-tournament --season 2026-2027 --tournament-id rvv-0095 --reason "<text that clubs and parents may read>"
rvv-miniputt season cancel-tournament --season 2026-2027 --tournament-id rvv-0095 --reason "<the same text>" --confirm <code>
```

Do not unapprove the tournament or release its protections first. A changed season, reason or tournament gives another code, so preview again. The answer lists who must be told. The public plan shows the cancellation only after the next publication, so for a late cancellation offer to publish right away. Use a `cancel` batch operation instead when the tournament is only held back until something is settled, or when the cancellation belongs to a larger scenario; `"final": true` on that operation means the same as the command.

Distinguish cancellation from postponement. Inspect booking and publication status, the reason and affected roster, participant appearance deficits, host obligation and downstream tournaments. Preview the cancellation and feasible replacement/reassignment alternatives; never silently remove accepted commitments. Apply only through supported canonical cancel/batch operations and explicit narrow regression acceptance when actually authorized; for a reviewed cancellation candidate, `season batch` can accept the exact reviewed consequence set with `--accept-reviewed-consequences` instead of reconstructing per-team arguments (see `season.md`). Preserve cancellation provenance and verify every affected team.

## Restore
A cancelled tournament whose cancellation reason no longer holds (for example the host calendar now carries the event the cancellation said was missing) is reinstated with the `restore` batch operation, never by editing canonical state. Establish the new evidence first (`booking-reconciliation.md`), then build one scenario: `restore` plus a `move` when the authoritative interval differs from the stored placement, with `--scope` naming the tournament. `restore` clears only the cancelled flag and reason; it does not revive released guest reservations or released booking authority, so re-confirm the booking afterwards through its own action. Like a cancellation it changes every non-guest participant's appearance count, so preview first and apply the exact reviewed consequences (`--accept-reviewed-consequences`). The report's `restorations[].notifications_required` names the host to inform.

## Add or materialize
Distinguish a new tournament obligation from an existing unplaced obligation. Check authoritative registrations, host responsibility, age eligibility, capacity, calendar evidence, participation targets, spacing and other tournaments. Prefer repository `unplaced_tournament_placement` findings and revision-bound materialization options when applicable. Never hand-create a tournament in canonical JSON or infer booking from a free calendar slot. If there is no supported canonical creation path, report the capability gap.

## Change roster
Differentiate one-tournament replacement, true two-tournament swap, removal without replacement, season/age-group withdrawal, guest-place change and registration-set change. Use the matching dry-run in `season.md`; evaluate consequences for every displaced and added team. Never cross age groups or treat the displaced team as free capacity. Use atomic batch for coupled changes; explicit acceptance is required for named material regressions. A team rename uses the identity correction path, not roster replacement.

## Coupled scenarios (atomic batch)
Use one scenario document for coupled changes such as a donor/recipient rotation or a cancellation plus replacement. Build it on `season batch`; do not sequence single mutations, which expose unsafe intermediate states.

Scenario schema `canonical-scenario/1`:

```json
{
  "schema": "canonical-scenario/1",
  "scope": ["u10-a-20260912", "u10-b-20260920"],
  "operations": [
    {"op": "swap_participants", "tournament_a": "u10-a-20260912", "team_a": "Y1",
     "tournament_b": "u10-b-20260920", "team_b": "W1"}
  ]
}
```

Operations are `move`, `swap_participants`, `cancel`, `restore`, `remove_participant`, `add_participant` (`tournament_id`, `add_team`; takes an open place) `replace_participant` (`tournament_id`, `remove_team`, `add_team`) and `add_tournament` (`tournament_id`, `age_group`, `host_club`, `arena`, `date`, `start_time`, `teams` as a list of labels; a complete extra tournament with an id that was never used, which no other operation in the batch may change). An incoming team must be a registered same-age team. Several replacements across tournaments preview and apply as one reviewed, revision-bound batch. `scope` lists every tournament the scenario may change; any change outside it refuses the batch. A bare JSON array of operations is still accepted, but it carries no scope, so pass `--scope` explicitly. Unknown schema versions and keys are refused.

Preview without writing, binding the preview to the revision you reviewed:

```
rvv-miniputt season preview --season 2026-2027 --operation batch \
  --operations-file rotation.json --request-id rotate-y1-w1 \
  --expected-revision <reviewed-revision> --fail-on-blocked --json
```

The preview also returns `reviewed_token` (the exact reviewed scenario identity) and `details.booked_fairness`, which reports booked-reality participation before and after for every impacted team. Its typed `consequences` block lists `affected_teams` with before, after and delta counts, the `basis` (`booked_reality` for batches, `planned_schedule` for single operations, where `provisional` is unset), and `material_regressions` per team role. Its typed `findings` block classifies hard findings against the pre-batch baseline into `resolved`, `unchanged_accepted`, `unchanged_unaccepted`, `introduced`, `worsened`, `materially_modified` and `improved`, with the classifier's own `acceptable` verdict and `blocking` list; replace, swap, move and remove classify against the same pre-operation baseline through one shared gate, so their `classified` is true whenever verification ran (including a refused dry-run); `classified` is false only when no comparison ran. Apply exactly the reviewed scenario by passing the same revision and token:

```
rvv-miniputt season batch --season 2026-2027 --operations rotation.json \
  --request-id rotate-y1-w1 --expected-revision <reviewed-revision> \
  --reviewed-token <reviewed-token> --actor <operator>
```

Apply refuses without both `--expected-revision` and `--reviewed-token`. The token covers the normalized operations, the scope, the request id, the gate inputs (operational opt-ins, regression acceptances and the reviewed-consequence token) and the candidate fingerprint. Editing any of these after the preview refuses the apply before any write, even when the canonical revision still matches. The actor and note are not covered. A changed revision also refuses, and the commit itself is a compare-and-swap, so a concurrent writer refuses the batch. The preview verdict is `safe_to_apply`, `blocked` or `stale_revision`; exit code 3 means not `safe_to_apply`. Re-run the preview after any refusal rather than editing the scenario to match a new revision.

A bounded repair option from `season repair-options` is previewed through the same contract, without writing:

```
rvv-miniputt season preview --season 2026-2027 --operation repair \
  --option-id <option-id> --finding <finding-id> \
  --expected-revision <reviewed-revision> --fail-on-blocked --json
```

Its `consequences` block has basis `booked_reality`: `affected_teams` lists every team in a tournament the repair changes, with booked participation before and after, half-season counts and unconfirmed participations, and `provisional` is true when booking coverage is incomplete. `planned_affected_teams` gives the planned-schedule counts for the same teams. `material_regressions` carries the season-wide adoption regressions and each affected team's own regressions. Apply the option with `season apply-repair` against the same revision.

## Verify the applied change
After every applied schedule change (move, swap, replace, remove, cancel, restore, withdrawal, retirement, batch or repair), check what it did before exporting or closing the request. A successful apply only means that the gates allowed the write.

```
rvv-miniputt season verify-change --season 2026-2027 --request-id rotate-y1-w1 \
  --finding <intended-finding-or-constraint-id> --json
```

Pass `--finding` once for each finding or request constraint the change was meant to resolve; a repair's own finding is included automatically. Use `--since-revision <reviewed-revision>` instead of `--request-id` to check the net effect of everything applied since that revision. The command never writes.

| Status | Exit | Meaning and next step |
|---|---|---|
| `VERIFIED` | 0 | In effect, the intended findings are resolved, the season verifies, and no actionable finding is new or worse. |
| `REGRESSED` | 1 | In effect and the season verifies, but `reasons` lists actionable findings that the change introduced or worsened and that still stand. Report each one. It can be the expected result of a reviewed cancellation. |
| `NOT_VERIFIED` | 1 | A later change replaced it, an intended finding is still open, or the season fails hard verification or published-baseline reconciliation. Do not close the request. |
| `NOT_CHECKABLE` | 2 | Unknown request id or revision, an intended finding that was not open before the change, or a change without recorded evidence. Never report this as success. |

The JSON report has contract `canonical-change-verification/1`. `findings.buckets` classifies the change's own effects, `affected_teams` gives booked participation before and after with any `accepted_regressions`, and `later_changes` lists what was applied afterwards. The effects are recorded in the decision history when the change is applied, so later changes are not attributed to this one. Changes applied before that recording existed stay `NOT_CHECKABLE`, and team renames are not covered; use `season findings` and `season lifecycle` for the current state in those cases.

## Team retirement / season-age withdrawal
Before treating a season/age-group withdrawal as roster removals, determine whether the withdrawing team or club owns any future hosting obligations in that age group. A genuine team retirement is not equivalent to `remove-participant` and must not leave an active home tournament behind with only visiting teams.

Classify future affected tournaments from the effective date into hosted obligations and away participation. Hosted obligations must be cancelled or otherwise explicitly resolved as hosting obligations; do not silently transfer hosting responsibility. Away appearances use the durable participation-withdrawal path and preserve completed/historical participation. After the withdrawal, evaluate affected away tournaments for safe same-age rebalancing using booked-reality participant fairness, spacing, travel, accepted requests/protections and locks; unresolved vacancies may remain explicit rather than forcing a materially worse substitution.

Use the first-class repository-owned retirement capability:

```bash
scripts/rvv-miniputt season retire-team \
  --season <season> \
  --club <host-club> \
  --team <team-label> \
  --age-group <age-group> \
  --effective-from <YYYY-MM-DD> \
  --request-id <stable-request-id> \
  --dry-run
```

The dry-run classifies every future affected tournament into:
1. **Hosted obligations** (tournaments the retiring club hosts) -> cancelled with `cancellation_reason: team_retirement` and provenance recorded
2. **Away participation** (tournaments hosted by other clubs) -> team withdrawn with durable age-group withdrawal record (`effective_from`)
3. **Rebalance proposals** for affected away tournaments, evaluated against booked-reality fairness, spacing, travel, locks, protections and active requests; unresolved vacancies reported explicitly

The preview exposes hosted cancellations, away withdrawals, rebalance proposals, unresolved vacancies, and material consequences (verification, hosting responsibility, change protections, request constraints) separately so the operator can inspect before applying.

To apply, repeat the same command without `--dry-run`. Optionally accept rebalance proposals with `--accept-rebalance --rebalance-proposals <json-file>`.

The operation is atomic, revision-bound, and runs through the normal canonical consequence/verification gates. It preserves existing booked reality everywhere outside the retirement scope. It never reopens planning or globally replans the season.

Do not interpret a genuine team retirement as a batch of `remove-participant` operations; that preserves hosting obligations and leaves an active home tournament with only visiting teams. Use the `retire-team` command instead.

## Repair
Inspect fresh findings, direct options and bounded search; preserve valid placements when only roster is defective. Use the repository's verified option, operational-acceptability and consequence gates. Search exhaustion is not infeasibility. Do not mutate the season through temporary moves merely to expose another option.
