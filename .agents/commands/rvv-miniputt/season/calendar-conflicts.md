# RVV Miniputt: season — Resolve fixed external calendar conflicts

Load from `../season.md` when `season export` refuses because tournaments conflict with fixed external calendar intervals, or when the dry run below lists conflicts. Read `AGENTS.md` and `.agents/skills/rvv/SKILL.md` first. The commands work on a `published_sealed` season and change only the named tournament.

## Rule: the calendar decides the time

A planned duration only reserves enough ice. Once a tournament is on a trusted club calendar, the calendar's time is the truth. Adopt it in the plan and the export. Do not report a small difference as a clash and do not ask the club about it.

```bash
scripts/rvv-miniputt season follow-calendar --season <season> --dry-run
scripts/rvv-miniputt season follow-calendar --season <season>
```

`season refresh-calendars` runs the same step after it stores new evidence. It covers every tournament that has not been played:

- The calendar lists the tournament: its exact date, start and end are adopted, also when the club moves the event later the same day. A stated time that the calendar replaces is kept as history, and an accepted change that fixed the start time follows the calendar. Accepted changes to the date, hall or teams still hold.
- The club changed the time or the title of an event that is already bound to the tournament: the calendar's own event id shows that it is the same event, and the plan follows it, also to a time that no longer overlaps. This works for calendars that give events an id, from the first refresh that stores the ids.
- The club confirmed the booking but never stated an end, and the planned end runs into the next fixed event: the tournament ends when that event starts.
- An adopted time that is short for the planned games is still adopted. The result prints a `check:` line; tell the operator, because the games may need adjusting.

The command leaves these for review and prints why: a pinned club time, a stated end that another event overlaps, several events that could be the tournament, an event for the same age group at another time that day, a bound event that the club moved to another date or renamed to something else, too little ice for the games before the next event, and a time that breaks another rule. It never follows a club whose calendar is not trusted. Use the steps below only for what is left.

## When the export refuses

`season export` refuses a conflicting season that has no publication history next to its season root: before the first publication, or on a copied season without its `export/` directory. When a published export exists, the export preserves the canonical schedule and does not refuse. The conflicts are then only visible in the dry run, so check it before you republish.

`season normalize-placements` without `--dry-run` is not a resolution. It moves the tournament out of the schedule, and a sealed season refuses it.

## 1. List the conflicts

```bash
scripts/rvv-miniputt season normalize-placements --season <season> --dry-run
scripts/rvv-miniputt season inspect tournament --season <season> --tournament-id <id>
scripts/rvv-miniputt season approvals --season <season>
```

The dry run writes nothing. For each tournament it prints the id, host, arena, interval and every overlapping event with its title, interval and event fingerprint. Add `--json` for the structured `conflicts` list. A tournament that is approved and locked is confirmed and is not listed.

An `unplaced_tournament_placement` finding with reason `fixed_external_calendar_conflict` is something else: that tournament is already out of the schedule and does not affect the export. Place it with `blockers-and-repair.md`.

## 2. Pick the case by evidence

Use the first case that the evidence supports. Overlap alone never shows that an event is the tournament's booking. Compare the title, age group, interval and what the club said, and follow `../booking-authority.md` for which source owns the interval. When the evidence does not settle it, ask the club and leave the conflict in place.

### Case 1: the event is the tournament's own booking

Bind the event. The canonical date, start and duration become the exact event interval, and the placement is approved and locked.

```bash
scripts/rvv-miniputt season confirm-calendar-booking --season <season> --event-fingerprint <fingerprint> --tournament-id <id> --note "<why this is the same booking>" --dry-run
scripts/rvv-miniputt season confirm-calendar-booking --season <season> --event-fingerprint <fingerprint> --tournament-id <id> --note "<why this is the same booking>"
```

If the event replaces an earlier manual booking with another interval, add `--supersede-manual-assertion <manual-booking-id>` as described in `../booking-authority.md`.

The command refuses when another fixed event still overlaps the accepted interval. Some calendars list one booking as several events, for example one row for each visiting club. Only one event can be bound. When the booked interval equals the rows' interval, a recorded booking (case 2) is enough: the rows count as that booking and the conflict clears. When the interval differs, no supported command clears it; report that as a capability gap. Do not move or cancel a booked tournament to make the list empty.

### Case 2: the club confirmed the slot by other means

Record the interval that the club stated, with its source. Leave out the `--stated-*` options when the club stated no interval; do not copy times from the calendar or the plan.

```bash
scripts/rvv-miniputt season booking-set --season <season> --tournament-id <id> --status booked --stated-start <HH:MM> --stated-end <HH:MM> --reference "<email id/date/sender>" --note "<source summary>" --dry-run
scripts/rvv-miniputt season booking-set --season <season> --tournament-id <id> --status booked --stated-start <HH:MM> --stated-end <HH:MM> --reference "<email id/date/sender>" --note "<source summary>"
scripts/rvv-miniputt season approve --season <season> --tournament-id <id> --note "<source summary>"
```

Add `--supersede` when an active assertion for the same slot has another conclusion or interval. The conflict clears when the stated interval does not overlap the event, for example when only the planner's default duration reached into it. The assertion does not override an event that still overlaps, and `season approve` then refuses. In that case the event is the club's own row for this booking (case 1) or a genuine clash (case 3).

### Case 3: the clash is genuine

Find a slot, preview it, and move the tournament there. `move-candidates` checks nearby dates at the same time; a candidate is not a booking.

```bash
scripts/rvv-miniputt season move-candidates --season <season> --tournament-ids <id>
scripts/rvv-miniputt season move --season <season> --tournament-id <id> --date <YYYY-MM-DD> --start-time <HH:MM> --request-id <request-id> --dry-run
```

Continue only when the preview is not blocked. Two blockers have their own release command:

- An approved or placement-locked tournament must be unapproved first.
- `change_protection_acceptable` means an earlier accepted request fixed this slot. Release that protection only when the new request replaces it; `season protections` lists the ids.

A new slot at a host whose calendar is not trusted, or on ice the host controls, is refused without an operator decision for exactly that slot. The preview prints the value to pass back; follow the placement-exception rules in `tournament-changes.md`.

```bash
scripts/rvv-miniputt season unapprove --season <season> --tournament-id <id> --note "<reason>"
scripts/rvv-miniputt season protections --season <season>
scripts/rvv-miniputt season release-protection --season <season> --protection-id <protection-id> --note "<which request replaces it>"
```

Repeat the preview, then apply the same move without `--dry-run`:

```bash
scripts/rvv-miniputt season move --season <season> --tournament-id <id> --date <YYYY-MM-DD> --start-time <HH:MM> --request-id <request-id>
```

Booking evidence for the old slot does not follow the tournament. When the club confirms the new slot, use case 1 or case 2 for it.

### Case 4: no slot is available

Cancel through one reviewed batch, so the reason and the effect on each team are recorded. Follow `../tournament-maintenance.md` for what to check first. Write the scenario file:

```json
{
  "schema": "canonical-scenario/1",
  "scope": ["<id>"],
  "operations": [{"op": "cancel", "tournament_id": "<id>", "reason": "<recorded reason>"}]
}
```

A cancellation changes every participant's appearance count. The first preview therefore returns `verdict.review.token`. Repeat the preview with that token, and apply with the `expected_revision` and `reviewed_token` from the second preview. An active protection or approval is released as in case 3.

```bash
scripts/rvv-miniputt season preview --season <season> --operation batch --operations-file <file.json> --request-id <request-id> --json
scripts/rvv-miniputt season preview --season <season> --operation batch --operations-file <file.json> --request-id <request-id> --accept-reviewed-consequences <review-token> --accept-regression-reason "<recorded reason>" --json
scripts/rvv-miniputt season batch --season <season> --operations <file.json> --request-id <request-id> --accept-reviewed-consequences <review-token> --accept-regression-reason "<recorded reason>" --expected-revision <expected-revision> --reviewed-token <reviewed-token>
```

## 3. Verify and export

```bash
scripts/rvv-miniputt season normalize-placements --season <season> --dry-run
scripts/rvv-miniputt season lifecycle --season <season> --json
scripts/rvv-miniputt season blockers --season <season>
scripts/rvv-miniputt season export --season <season>
```

The resolved tournament is gone from the dry run and every other entry is unchanged. On a sealed season `reconciliation.ok` stays `true`. Exporting does not publish; continue with `../republish.md` when the operator asks for that.
