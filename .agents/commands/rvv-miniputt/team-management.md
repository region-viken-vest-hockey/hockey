# Team management (lazy-loaded)

Load for registration, identity, withdrawal, participation, roster or guest-place requests. Use the relevant `season.md` commands and `tournament-maintenance.md` for affected tournaments.

Classify label-only rename versus one-tournament roster change versus authoritative registration-set change versus genuine season/age-group withdrawal. Label corrections use rename-team dry-run and atomic apply; do not create a different team. Update the controlled registration input (`inputs/registrations/registered-teams.csv`) through its supported workflow first, then add a late-registered team to the canonical pool with `season add-registered-team` (below); never replan or edit canonical roster JSON; do not directly edit canonical roster JSON. Genuine withdrawal must preserve historical participation and use durable withdrawal provenance, not an ad hoc deletion. A one-tournament dropout does not authorize season-wide withdrawal.

For replacements, swaps and guest capacity, preview all affected teams and verify age eligibility, tournament counts, spacing, opponent exposure, hosting, locks and accepted requests. Use canonical atomic operations and explicit narrow regression acceptance only when granted. Reconcile the final eligible pool and regenerated games.

## Late-registered team (registration-set change)

The registered pool used by `replace-participant`, `inspect candidates`, participation fairness and hosting/home-representation views is the team list frozen in the promoted season. After the team is in the registration input:

```bash
scripts/rvv-miniputt season add-registered-team --season <season> --club "<club>" --team "<label>" \
  --age-group <age> --effective-from <YYYY-MM-DD> --request-id <id> --dry-run --json
scripts/rvv-miniputt season add-registered-team ... --apply \
  --expected-revision <before_canonical_revision from the dry-run> \
  --expected-registration-fingerprint <registration_input_fingerprint from the dry-run>
```

Apply requires both values, copied from the dry-run JSON (`before_canonical_revision` and `registration_input_fingerprint`); it refuses with `expected_revision_required` / `expected_registration_fingerprint_required` without them, and with `stale_revision` / `registration_input_changed` if the season or registration CSV changed since the dry-run.

It adds only that team (placements, approvals, bookings, locks and other participants are untouched; the dry-run reports a before/after preservation proof), records the effective date in the decision history and the promoted context, and refuses with typed codes: `unknown_club`, `unknown_age_group`, `duplicate_label`, `not_in_registration_input`, `stale_revision`. Re-adding an existing team is a no-op. Assign the team to tournaments afterwards with the normal replace/guest procedures.
