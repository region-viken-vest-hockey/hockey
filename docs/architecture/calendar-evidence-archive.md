# Calendar evidence and publication record storage

Calendar facts are large (about 1,000 events per club) and nearly identical
between refreshes, so they are stored once as content-addressed chunks and
referenced by digest. This applies to every place that used to embed them:
the replaced-snapshot archive (`previous_snapshot`) and
`schedule.json` (`verification_context.problem` and the refresh history).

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
- `verification_context.calendar_evidence_history` (one full record per refresh) is
  stored as one chunk per record; `schedule.json` keeps only
  `calendar_evidence_history_index`, the digest of the ordered index chunk. The file
  therefore stays the same size however many refreshes a season has had, and a
  refresh adds one record and one short index.
- Loading verifies every chunk digest and the rebuilt snapshot hash; order and
  duplicates are preserved exactly. A missing or altered chunk fails closed.

## Publication records

`season_lifecycle` in `decisions/operations.json` keeps one complete record per
publication, including every tournament and the decision snapshot at that time.
Successive records are nearly identical, so each large list or mapping inside it is
stored as chunks in `evidence/lifecycle/chunks/` with the format above, and the file
holds references only (`$rows` for a list, `$items` for a mapping). The logical
decisions, the canonical revision, rollback and the publication audit are unchanged,
and a missing or altered chunk fails closed.

An existing season that still holds the records inline keeps that form on every
ordinary commit. Only the re-encoding command below converts it. The publication
checkpoint must include new files under `evidence/lifecycle/chunks/`.

On a copy of the 2026-2027 season the command takes `decisions/operations.json` from
8.9 MB to 85 KB and `schedule.json` from 2.0 MB to 1.4 MB, with the same revision and
the same booking status, findings, change and publication reports.

## What is not a partition

`export_context.json` is the presentation snapshot written once at promotion. It holds
no operational fact and is outside the canonical revision, so it stays a separate file
and is not listed in the `season.json` manifest.

## Dual read and migration

Legacy `evidence/calendar/<sha>.json` snapshots and inline `schedule.json` files
stay readable. A reference to a legacy path resolves to the chunked form by digest
once the legacy file is gone. The next canonical commit writes the new encoding.

One-off re-encoding of an existing season (lossless; compares logical payloads and
the canonical revision before and after, and each snapshot against its original
before deleting it). It covers the calendar facts, the refresh history and the
publication records, and reports each canonical file's size before and after:

    python -m tournament_scheduler.infrastructure.canonical_calendar_migration <season> --root season [--dry-run]

## Removing private details

New calendar titles and operator names are cleaned when they are read. To apply the same rules
to what was stored earlier, or again after a word has left the list of public title words:

    python -m tournament_scheduler.tools.remove_private_details --season <season> --files export [--dry-run]
    python -m tournament_scheduler.tools.remove_private_details --files <gh-pages checkout> [--dry-run]

This is the one operation that deletes archived evidence. A cleaned snapshot gets a new content
address, its references follow, and the replaced file is removed. The canonical revision
advances, so a fresh export and audit are needed. Bookings, verification and earlier
publication records are unchanged. A cleaned `runs/` page keeps its `_meta.json`, so it can still
be rolled back to. Earlier Git commits still hold the original files.

## Deferred

- Whether archived snapshots belong in git at all (or an ignored archive that audit
  resolves by digest) is an owner decision; the chunk layout works for either.
