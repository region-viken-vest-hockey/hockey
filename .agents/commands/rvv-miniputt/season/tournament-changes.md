# RVV Miniputt: season — Changing approved tournaments and participants

Load from `../season.md` when routed here. Read `AGENTS.md` and `.agents/skills/rvv/SKILL.md` first; the lifecycle boundary and inspection path in `../season.md` still apply.

## Change an approved tournament

Do not bypass approval protection. First revoke the approval/locks explicitly:

```bash
scripts/rvv-miniputt season unapprove \
  --season <season> \
  --tournament-id <durable-id> \
  --note "<reason>"
```

Then apply the requested canonical move:

```bash
scripts/rvv-miniputt season move \
  --season <season> \
  --tournament-id <durable-id> \
  [--date YYYY-MM-DD] \
  [--arena "..."] \
  [--host-club "..."] \
  [--start-time HH:MM] \
  --request-id <request-id>
```

An arena or host club that neither the club registry nor this season knows is refused, and the refusal lists the valid names. Never invent a rink name: a misspelled rink would look like one that is always free.

A tournament dated before today has been played and is locked, and nothing can be moved to a past day. When the club says the record is wrong, for example that a tournament was called off on the day, write the correction as a scenario file and preview it with `season batch --dry-run --played-correction "<who said what>"`. Apply with the same reason. When only the time it ended is wrong, use `season booking-set` with `--stated-start` and `--stated-end`. Never use a correction to make a coming change fit.

Do not alter participants or unrelated tournaments to make a targeted move fit unless the operator instead asked for replanning. A rejected move must leave canonical state unchanged.

A move is refused by default when it would newly place the tournament inside the host's `fixed_busy`/external-calendar interval, at a host with no trustworthy calendar, on a day that the host's calendar was not completely read for, or in a host-controlled (`movable_busy`) slot that needs host confirmation -- even though `verify_candidate` may report such a placement as hard-valid manual work. This is deliberately stricter than hard validity: an automatic maintenance move must not trade a usable placement for known manual work. Use `--dry-run` to read the compact verdict (every blocker, new/worsened/resolved violations, before/after placement), or add `--verbose` for the full payload including `move_preview.operational_acceptability` (`regressions`, `requires_operational_opt_in`). Changing the date, start, host or arena of a tournament that already sits at such a host is a new placement and is judged again.

Only an operator decision for that exact placement authorizes it. The refusal and the dry run print the exact value to pass back:

```bash
  --placement-exception 'tournament=<id>;date=...;start=...;minutes=...;host=...;arena=...;rules=<codes>;reviewed=<revision>' \
  --placement-exception-reason "<why>" \
  --placement-exception-source "<who or what confirmed it>"
```

- Copy it unchanged. A different placement, an unnamed rule or a changed canonical revision is refused; preview again and ask again.
- Repeat `--placement-exception` for each tournament in a batch. `--allow-manual-placement` and `--allow-host-confirmation` authorize nothing on a canonical season.
- The exception is stored with the canonical decisions and history. It is not a booking confirmation and does not follow the tournament to another date, time, duration, host or arena.
- Never infer it from a technically successful verification, and never supply it for an automatic improvement.

`season audit-placements --season <season> [--json]` is read-only and classifies every placed tournament: `PASS`, `AUTHORIZED_EXCEPTION`, `REVIEW_REQUIRED` or `BLOCKED`, plus recorded exceptions that no longer match. It never changes bookings, locks or publication eligibility. Take `REVIEW_REQUIRED` items to the operator; a confirmed booking stands until the operator says otherwise.

Reapprove only when the new placement is actually confirmed/booked.


## Replace one tournament participant safely

**In a published season, ask before any team leaves a tournament** (`.agents/skills/rvv/production/SKILL.md`, "Teams have their schedules"). Give the approval as `removal_reason` on the batch operation or as `--note` on `replace-participant`, `swap-participants`, `remove-participant` or `apply-repair`; without it the change is refused. `teams_removed` in the preview names the teams, and `approval_required` is true in the preview of a single command that needs it. Before publication no approval is needed.

Use this for a one-tournament substitution: "replace team A with registered same-age team B in this tournament". It keeps the date, time, arena and host unchanged, regenerates games, and reports consequences for the outgoing and incoming teams.

```bash
scripts/rvv-miniputt season replace-participant \
  --season <season> \
  --tournament-id <id> \
  --remove-team "<outgoing team>" \
  --add-team "<incoming team>" \
  --request-id <request-id> \
  --dry-run --json
```

Do not invent a second tournament for a plain substitution. Use `swap-participants` only when the operator requested a two-tournament exchange.

## Cancel a tournament

`season cancel-tournament` previews and cancels one tournament that will not be played; see **Cancel** in `../tournament-maintenance.md`.

## Retire a team (cancel hosted tournaments + withdraw from away tournaments)

Use this when a team/hosting unit ceases both participation **and** future hosting responsibility
for an age group. This is a single canonical maintenance operation that:

- **cancels** all future tournaments for which the retiring team/club owns the hosting responsibility
  (preserving provenance that they were planned hosting obligations cancelled due to retirement);
- **withdraws** the retiring team from away tournaments hosted by other clubs, recording a
  durable age-group withdrawal so the team cannot be reintroduced later by repair/search;
- **analyzes rebalance** for affected away tournaments, proposing eligible same-age replacements
  that respect booked-reality fairness, spacing, travel, locks, protections and active requests.

Do **not** use `remove-participant` / `participation-withdrawal` / `batch cancel` for a genuine
retirement. Those paths preserve date/time/arena/host/booked occupancy and only mutate rosters,
which is operationally wrong for hosted tournaments: it leaves an active home tournament with
only visiting teams and silently transfers the hosting burden.

```bash
scripts/rvv-miniputt season retire-team \
  --season <season> \
  --club "<registered club identity>" \
  [--host-club "<literal host_club on home tournaments, when it differs from --club>"] \
  --team "<team label>" \
  --age-group <age> \
  --effective-from <YYYY-MM-DD> \
  --request-id <stable-request-id> \
  [--actor <operator>] [--note "<reason>"] \
  [--dry-run --json]
```

Use `--dry-run` first. The preview exposes:

- `classification.hosted_tournaments.cancel` — tournaments to be cancelled as hosting obligations
- `classification.away_participation.remove_from` — tournaments the team is withdrawn from
- `classification.rebalance.proposals` — candidate replacements for affected away tournaments
- `classification.rebalance.unresolved_vacancies` — away tournaments with no viable rebalance
- `classification.can_apply` — whether the retirement can be applied as-is (requires
  `verification.ok`, `hosting_responsibility.ok`, `change_protections.ok`,
  `request_constraints.acceptable`, an empty `approved_tournaments` and no `refusal`). It is decided by
  running the apply without saving, so a yes here is a yes there
- `classification.approved_tournaments` — affected tournaments that must be unapproved first, and approved
  again afterwards if they are still played
- `classification.can_apply_with_rebalance` — whether it can be applied once the suggested teams take
  the empty places

If `can_apply` is false because away tournaments are underfilled, review the rebalance
proposals, save them to a JSON file, and re-run with `--accept-rebalance` and
`--rebalance-proposals <file>`. Add `--dry-run` first: that preview checks the retirement together with
those teams, and `can_apply` then answers for exactly what the apply would write.

```bash
# preview
scripts/rvv-miniputt season retire-team --season 2026-2027 --club "Kongsberg/Tønsberg" \
  --team "Kongsberg/Tønsberg" --age-group Ju12 --effective-from 2026-09-01 \
  --request-id kongsberg-ju12-retire-2026 --dry-run --json

# apply with rebalance (using proposals from preview)
scripts/rvv-miniputt season retire-team --season 2026-2027 --club "Kongsberg/Tønsberg" \
  --team "Kongsberg/Tønsberg" --age-group Ju12 --effective-from 2026-09-01 \
  --request-id kongsberg-ju12-retire-2026 --accept-rebalance \
  --rebalance-proposals /tmp/rebalance.json
```

**Critical routing guidance:**

> Before processing a season/age-group withdrawal, determine whether the withdrawing team or
> club owns any future hosting obligations for that age group. A withdrawal from a hosted
> tournament is not a participant-removal problem. Future tournaments hosted on behalf of the
> retiring team/club must be cancelled or otherwise explicitly resolved as hosting obligations.
> Use participant removal only for the team's away appearances. After those changes, evaluate
> whether affected away tournaments should be rebalanced.

The harness must call the repository-owned `retire-team` preview/apply flow rather than
inferring hosted-vs-away semantics itself. The `host-club` parameter handles cooperative
teams whose hosting responsibility is assigned to one parent club (e.g. a team registered
as `Kongsberg/Tønsberg` that hosts as `Kongsberg`).


