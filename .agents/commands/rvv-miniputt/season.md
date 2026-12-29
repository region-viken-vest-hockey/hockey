# RVV Miniputt: season

Read `AGENTS.md` and `.agents/skills/rvv/SKILL.md` before changing canonical season state.

Use this procedure once a verified schedule is becoming or has become the durable operational baseline for club review/ice booking. Repository code owns validation, locks, change cost, verification, persistence and export. The harness chooses the operator-intended action and reports the result; it must not hand-edit `season/<season>/schedule.json`, `decisions.json`, checkpoints or generated exports.

## Lifecycle boundary

Before promotion, create/review the season through the canonical interactive Stage 1–4 flow in `run.md`.

When the operator deliberately accepts that verified schedule as the operational baseline, promote it once:

```bash
scripts/rvv-miniputt season promote --work-dir .pipeline --season <season>
```

Promotion is bound to the reviewed Stage 4 handoff. It verifies the exact reviewed candidate against the verification context that accepted that Stage 4 export, then records the source run/fingerprint and context provenance in `promoted_from`. It refuses with an explicit stale/missing-provenance error if the Stage 4 export is incomplete/stale, the Stage 3 candidate no longer matches the reviewed export, the source run has changed, or the verification context is missing. It never silently rebuilds the problem from newer Stage 1/2 state or falls back to context-free verification.

Promotion is deliberate and exclusive. Do not use `--force` merely because a canonical season already exists; a normal later Stage 3 run is baseline-aware and must optimize around that canonical state instead of replacing it. `--force` only replaces existing canonical state; it is not a verification bypass.

After promotion, prefer the canonical season commands for normal club feedback and stabilization work.

## Published-season lifecycle

Publication is what makes the season operational. The **first successful publication seals the season automatically**; a season published before this feature existed is backfilled explicitly:

```bash
scripts/rvv-miniputt season lifecycle --season <season> --json
scripts/rvv-miniputt season seal-published --season <season>
```

`season seal-published` locates the real published baseline through authoritative publication history (never a supplied export directory), records the immutable baseline, derives publication omissions from the canonical plan at the publication revision, and requires explicit provenance for any post-publication materialization it must accept (`--attest-materialization <id>=<provenance>`). It fails closed if `published baseline + attested additions + recorded canonical mutations` does not exactly equal the current canonical projection. Do not work around a failure by snapshotting current state.

Once `published_sealed`, the season is maintenance-only. `season replan`, planner-generated `season apply`, mutating `season normalize-placements`, `season promote --force`, and a full/new pipeline run for the same window are refused by the service layer. Continue through the targeted canonical operations below. If a deliberate full restructuring is ever required, use the operator-only emergency escape hatch and record why:

```bash
scripts/rvv-miniputt season reopen-planning --season <season> \
  --reason "<operator reason>" --confirm-break-published-baseline
```

Never infer or auto-select reopening because a repair/replan path is convenient.

## Inspect state

```bash
scripts/rvv-miniputt season status --season <season>
scripts/rvv-miniputt season approvals --season <season>
scripts/rvv-miniputt season inspect tournament --season <season> --tournament-id <id>
scripts/rvv-miniputt season inspect constraints --season <season> --team "<club-or-label>"
scripts/rvv-miniputt season inspect constraints --season <season> --tournament-id <id>
scripts/rvv-miniputt season inspect candidates --season <season> --tournament-id <id>
scripts/rvv-miniputt season inspect candidates --season <season> --tournament-id <id> \
  --replace "<participant-label>" --legal-only
scripts/rvv-miniputt season inspect slots --season <season> --team "<team-label>" [--club <club>] --legal-only
```

`season inspect slots` is the inverse of `inspect candidates`: it ranks the future (>= `--from-date`, default today) tournaments where one registered team could take a place and which participant it would displace, each through the replacement dry-run gates, ordered legal first then by the displaced team's surplus over its own (pro-rated) target. It also lists `vacancies` (rosters smaller than the age group's largest). The ranking is not permission: in a published season, ask the operator to approve every team that would leave (`season/tournament-changes.md`). Then compose the chosen slots into one `season batch` scenario of `replace_participant` operations. A team registered late (`add-registered-team --effective-from`) is pro-rated: the before-Christmas share it could not play is not a deficit in fairness, consequence gates or slot ranking, and `participation-fairness` reports per age group capacity (places vs demand) instead of per-team regressions.

### Teams with too few tournaments

```
scripts/rvv-miniputt season shortage-candidates --season <season> [--club <club>] [--age-group <group>] --json
```

Start here instead of working out changes by hand. It takes the open shortages from the readiness check and proposes `add_participant` and `replace_participant` operations that pass every rule together. It never writes, and only changes tournaments after today (`--after`). A shortage from a period without a possible day left cannot be made up: `finished_shortage_count` counts those, and they need no follow-up. In a published season, ask the operator to approve each team that leaves (`remove_team`) and give the answer as its `removal_reason`; the preview is refused without it. Preview the `changes` list as one `season batch` before a person applies it. Each shortage that is left has a `reason`: `not_enough_places` needs an extra tournament (see below), `refused_by_rules` lists the rules in `refused_because`, and `search_limit` or `change_limit` means that there may be more to find, so narrow the search or apply and search again.

### Extra tournaments

```
scripts/rvv-miniputt season extra-tournament-candidates --season <season> [--age-group <group>] [--host <club>] --output <scenario.json> --json
scripts/rvv-miniputt season preview --operation batch --season <season> --operations-file <scenario.json> --request-id <id> --json
```

Use this when the tournaments together have too few places, so no roster change can help. A solver chooses host, day, start time and teams together, and the batch dry-run checks the proposal. It never writes. Do not place extra tournaments by hand or in a loop of your own.

- By default it only uses ice that a trusted calendar shows as free, and gives every team at least 14 days between tournaments. `--max-new` (10) and `--max-per-host` (3) limit the proposal.
- `missing_before` and `missing_after` count missing places. `proven_least_missing_in_reach` is the fewest that any proposal within the same limits can leave, so do not search again to beat it. `places_over_target` counts places that go to teams which already have enough, because a tournament must be full.
- `hosts_without_evidence` were left out. With `--include-unconfirmed-hosts` they are used too. Each such tournament is in `review.host_confirmations`, and the batch refuses it until the host has confirmed, also when the club's calendar is trusted but ends before that day: ask the host first, and pass the `placement_exception` to the batch only after the host has said yes.
- `--rest-days` below 14 gives more tournaments, and `review.shorter_rest` lists the teams for which a person must accept the shorter rest.
- `review.applicable` is true when the proposal can be applied as it is. A person decides which tournaments to add; remove an operation (and its id from `scope`) to leave one out, then preview again.

`season inspect` is the read-only domain interface for routine investigation: one tournament with its roster, approval/booking state, relevant request constraints and decision history; request constraints filtered by team/tournament/date; and registered same-age replacement candidates for a tournament. With `--replace`, candidate discovery also validates each candidate through the same replacement gates as `season replace-participant --dry-run` and returns an explicit per-candidate `verdict` (`safe_to_apply`/`blocked` plus `blockers`); use `--legal-only` to keep only candidates that pass. This is the supported way to find a legal replacement, so do not loop `replace-participant` as a probe. Every command supports `--json` for exact evidence, and none of them mutate canonical state.

A replacement dry-run/apply response carries a stable top-level `verdict` object (`status`, `applicable`, `checks`, `blockers`). Consume that domain verdict instead of re-deriving applicability from individual gate fields. Replacement and batch dry-runs are valid preview commands even when blocked: by default they exit 0 and report `verdict.applicable=false`; pass `--fail-on-blocked` when automation needs blocked previews to exit 3. Invalid CLI usage or non-preview apply refusal still exits non-zero and writes nothing.

A batch dry-run that produces material per-team consequences also carries `verdict.review` (`required`, the exact domain-level `consequences`, and a `token` identifying that reviewed candidate: baseline revision + candidate fingerprint + the **complete** material consequence set, independent of any `--accept-team-regression` already supplied). To apply the exact reviewed plan without reconstructing one `--accept-team-regression` per team/code, repeat the same batch with `--accept-reviewed-consequences <token> --accept-regression-reason "<reason>"`, plus `--expected-revision` and `--reviewed-token` taken from a dry-run run with those same accept flags. The reviewed token covers the gate inputs, so the token from the first dry-run (before acceptance) does not authorize the accepted apply; run the accepted dry-run first, then apply with its `before_canonical_revision` and `reviewed_token`. The token must match the recomputed candidate; a stale/different plan, a combined `--accept-team-regression`, or a token supplied when nothing remains to accept is refused. This is explicit reviewed acceptance, not a blanket force: it waives only those reviewed consequences, and every other gate still applies.

Use these repository-owned projections (and the other documented `season`/`status`/`findings` commands) instead of parsing `season/<season>/schedule.json` or `decisions.json` directly with `python -c`, `jq`, shell pipelines or temporary scripts. Raw parsing bypasses domain resolution (approval staleness, derived constraint satisfaction, registered-team validation) and duplicates it outside tests. If an operational question has no supported projection, treat it as a tooling gap: report it and add the projection at its canonical owner with tests rather than scripting around it. Generic developer debugging on non-operational artifacts is not a substitute for an operational answer.

Treat `season/<season>/schedule.json` and `decisions.json` as the current operational truth. `.pipeline` remains transient run/search/evidence state.

## Operation routes

Load only the focused procedure for the operation at hand. Each file owns its
commands; this router owns the lifecycle boundary and inspection path above.

- Club/operator change requests and supersession -> `season/change-requests.md`
- Semantic request constraints and coupled violation repair -> `season/request-constraints.md`
- Approval, locks, manual booking and host-confirmed ice -> `season/approvals-and-booking.md`
- Changing an approved tournament, replacing one participant, or retiring a team -> `season/tournament-changes.md`
- Removing a participant with no replacement or swapping participants -> `season/participant-changes.md`
- Publication blockers and localized findings repair -> `season/blockers-and-repair.md`
- Checking what an applied change did, right after apply (`season verify-change`) -> **Verify the applied change** in `tournament-maintenance.md`
- Export refused by, or dry run listing, fixed external calendar conflicts -> `season/calendar-conflicts.md`
- Replanning around the published baseline, export and the normal promoted flow -> `season/replan-and-export.md`
