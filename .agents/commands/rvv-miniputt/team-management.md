# Team management (lazy-loaded)

Load for registration, identity, withdrawal, participation, roster or guest-place requests. Use the relevant `season.md` commands and `tournament-maintenance.md` for affected tournaments.

Classify label-only rename versus one-tournament roster change versus authoritative registration-set change versus genuine season/age-group withdrawal. Label corrections use rename-team dry-run and atomic apply; do not create a different team. Update the controlled registration input (`inputs/registrations/registered-teams.csv`) through the source that owns it first (see below), then add a late-registered team to the canonical pool with `season add-registered-team` (below); never replan or edit canonical roster JSON; do not directly edit canonical roster JSON. Genuine withdrawal must preserve historical participation and use durable withdrawal provenance, not an ad hoc deletion. A one-tournament dropout does not authorize season-wide withdrawal.

For replacements, swaps and guest capacity, preview all affected teams and verify age eligibility, tournament counts, spacing, opponent exposure, hosting, locks and accepted requests. Use canonical atomic operations and explicit narrow regression acceptance only when granted. Reconcile the final eligible pool and regenerated games.

## The source of the team list

`source-state.json` beside the list names its owner. Never edit either file by hand.

- **SharePoint** (RVV): the team is registered in the form or the SharePoint list, and the sync replaces the list.
- **A file** (a region without SharePoint): `registrations import <file> --supplied-by "<role>" --dry-run`, show the operator the added and removed teams, then the same command with `--apply --reviewed-token <token>`. The file must hold every team, not only the new ones.

`wrong_source` means that the other source owns the list. Do not add `--take-over` or run `registrations set-source sharepoint` unless the operator has decided to change the source: `--take-over` stops the SharePoint sync. For all refusals see `docs/rvv-miniputt-input-formats.md`, "Where the registered-team list comes from".

Neither source changes a promoted season. Add the team there with the next command.

## Late-registered team (registration-set change)

The registered pool used by `replace-participant`, `inspect candidates`, participation fairness and hosting/home-representation views is the team list frozen in the promoted season. After the team is in the registration input (another CSV file can be named with `--registration-input`):

```bash
scripts/rvv-miniputt season add-registered-team --season <season> --club "<club>" --team "<label>" \
  --age-group <age> --effective-from <YYYY-MM-DD> --request-id <id> --dry-run --json
scripts/rvv-miniputt season add-registered-team ... --apply \
  --expected-revision <before_canonical_revision from the dry-run> \
  --expected-registration-fingerprint <registration_input_fingerprint from the dry-run>
```

Apply requires both values, copied from the dry-run JSON (`before_canonical_revision` and `registration_input_fingerprint`); it refuses with `expected_revision_required` / `expected_registration_fingerprint_required` without them, and with `stale_revision` / `registration_input_changed` if the season or registration CSV changed since the dry-run.

It adds only that team (placements, approvals, bookings, locks and other participants are untouched; the dry-run reports a before/after preservation proof), records the effective date in the decision history and the promoted context, and refuses with typed codes: `unknown_club`, `unknown_age_group`, `duplicate_label`, `not_in_registration_input`, `stale_revision`. Re-adding an existing team is a no-op. Then find it places. Before publication, use the normal replacement procedures. In a published season, use only the current tournaments:

1. an open place (`vacancies` in `season inspect slots`);
2. a place that a team has given up.

If that is not enough, stop and ask the operator. Name each team that would leave, the tournament, and its count before and after. A request to add a team is not a request to remove another one, also when that team is above its target or belongs to the same club. Whether to add an extra tournament (`season extra-tournament-candidates`) is a separate decision of the operator.
