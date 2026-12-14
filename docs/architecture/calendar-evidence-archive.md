# Calendar evidence snapshot archive

`season refresh-calendars` archives the replaced calendar payload
(`previous_snapshot`). Snapshot identity is unchanged: `previous_snapshot.sha256`
is `stable_payload_sha256` of the logical snapshot, so audit identity and
`calendar_fingerprint` are stable and no canonical revision bump is needed.

## Encoding (schema_version 2)

- `evidence/calendar/snapshots/<sha>.json`: manifest holding the snapshot with
  the large event/busy-date arrays removed, plus an ordered list of chunk digests.
- `evidence/calendar/chunks/<chunk-sha>.json`: immutable, content-addressed,
  one JSON row per line. Chunk boundaries are content-defined (about 32 rows), so
  an inserted/removed event only creates the chunk(s) it touches; following
  chunks are reused. Growth per refresh is the manifest plus changed chunks.
- Loading verifies every chunk digest and the rebuilt snapshot hash; order and
  duplicates are preserved exactly.
- Legacy (v1) `evidence/calendar/<sha>.json` files remain readable at their
  original path (dual read). No rewrite of history is required.

## Deferred

- `schedule.json` still embeds `verification_context.problem` (coordinate with the
  canonical-state partitioning); referencing it by fingerprint touches verify,
  booking-status and publication audit and is a separate, store-owned change.
- Re-encoding existing v1 files (a one-off migration) and whether archives belong
  in git at all.
