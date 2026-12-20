# Calendar evidence storage

Calendar facts are large (about 1,000 events per club) and nearly identical
between refreshes, so they are stored once as content-addressed chunks and
referenced by digest. This applies to both places that used to embed them:
the replaced-snapshot archive (`previous_snapshot`) and
`schedule.json` (`verification_context.problem`).

Identity is unchanged: `previous_snapshot.sha256` is `stable_payload_sha256` of
the *logical* snapshot, the schedule's problem fingerprint and the canonical
revision are computed from the *logical* payloads, and every consumer above the
canonical store still reads the full logical problem. No revision bump is needed
because no logical value changed; the physical encoding is owned by the store
(`canonical_season_layout`, `canonical_schedule_calendar`).

## Encoding

- `evidence/calendar/chunks/<sha>.json`: immutable, content-addressed. A row chunk
  holds one JSON row per line; an index chunk holds one sequence's ordered row-chunk
  digests. Boundaries are content-defined (about 8 rows, capped at 16), so an
  inserted/removed event only creates the chunk(s) it touches, and a scattered
  change rewrites little. Unchanged clubs reuse their index chunk.
- `evidence/calendar/snapshots/<sha>.json` (archive schema 2): the snapshot
  without its event arrays plus `sequences` (one index digest per club/array).
- `schedule.json`: `verification_context.problem` keeps its scalar fields and
  gets `calendar_sequences` (same shape) instead of the event/busy arrays.
- Loading verifies every chunk digest and the rebuilt snapshot hash; order and
  duplicates are preserved exactly. A missing or altered chunk fails closed.

## Dual read and migration

Legacy `evidence/calendar/<sha>.json` snapshots and inline `schedule.json` files
stay readable. A reference to a legacy path resolves to the chunked form by digest
once the legacy file is gone. The next canonical commit writes the new encoding.

One-off re-encoding of an existing season (lossless; compares logical payloads and
the canonical revision before and after, and each snapshot against its original
before deleting it):

    python -m tournament_scheduler.infrastructure.canonical_calendar_migration <season> --root season [--dry-run]

## Deferred

- Whether archived snapshots belong in git at all (or an ignored archive that audit
  resolves by digest) is an owner decision; the chunk layout works for either.
- `verification_context.calendar_evidence_history` is still inline and appends one
  entry per refresh.
