# Booking missing events: planned without booking, booked without a plan, and complete host calendars (lazy-loaded)

Load from `booking-reconciliation.md` when a planned tournament is absent from a worksheet or calendar, when a calendar tournament may be missing from the plan, or when a host/operator asserts that a complete host calendar is final. The shared evidence steps and completion boundary in `booking-reconciliation.md` still apply.

## Season and calendars in both directions

Start here. One command answers whether anything was removed or cancelled while its ice is still booked, and whether the season shows a tournament that its club calendar does not have:

```bash
scripts/rvv-miniputt season calendar-agreement --season <season> [--refresh] [--json]
```

It gives every upcoming tournament one coded outcome (`in_calendar`, a mismatch, or unverified with the reason and the recorded club confirmation) and lists what a publication would change since the last one. Report its result; do not compare the season and the calendars by hand or describe a result that it does not contain. `--refresh` checks a fresh scrape and writes nothing.

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | `AGREES` | Every upcoming tournament is in a recently read calendar, and no calendar tournament is missing. |
| 1 | `MISMATCH` | The calendars contradict the season. `operator publish` stops. |
| 2 | `NOT_PROVEN` | No contradiction, but something could not be checked, or a calendar was not read recently. Publishing continues and lists it. |

| Mismatch | Correct it by |
|---|---|
| `cancelled_but_in_calendar` | asking the club; restore the tournament, or have the club release the ice. When it is cancelled for good, `season cancel-tournament` records that from the start |
| `published_tournament_missing_from_season` | restoring it, or cancelling it through the canonical lifecycle |
| `calendar_event_not_in_season` | matching or adding the tournament; if it is unrelated, `season review-calendar-event` |
| `tournament_not_in_calendar` | asking the club; then move, cancel or have the ice booked |
| `calendar_has_another_slot` | following the calendar (`season follow-calendar`, a verdict as described below, or a move); with reason `accepted_event_changed_in_calendar` the club moved or renamed the bound event itself |

A tournament counts as found when its event covers the planned time or differs by at most 15 minutes. The report lists such small differences; adopt them with `season follow-calendar`. A larger difference the same day is `calendar_has_another_slot`. Read every unverified row too: `cancelled_waiting_for_club_to_remove_it` means that the tournament is cancelled for good (`season cancel-tournament`, or its team was retired) and the club still has it in its calendar. It does not stop a publication, because the public must see the cancellation first; remind the club until the row is gone. `cancelled_slot_has_another_event` means that a newly cancelled tournament's ice is still occupied, perhaps under another title.

A new or moved proposal without a booking is unverified in the publication that introduces it, so the host can be asked for ice. In later publications it must be in the calendar. Days that have passed count only when the season changes what is already published. The sections below explain each direction in detail.

## Judge events that no rule can read

Clubs change times a little and write titles such as "Knøttecup". A reader sees that it is our tournament, but no fixed rule does. Do this after each refresh, before you ask the club or accept a mismatch. Do not decide it in prose: only a recorded verdict counts.

```bash
scripts/rvv-miniputt season judge-calendar-events --season <season> --json
scripts/rvv-miniputt season judge-calendar-events --season <season> --verdicts <file.json> --judged-by "<model or person>" --dry-run
scripts/rvv-miniputt season judge-calendar-events --season <season> --verdicts <file.json> --judged-by "<model or person>"
```

The first command lists every tournament that was not found in its calendar, with the events that could be it. Judge each candidate that has no verdict from the facts in the list: title, host, age group, participating clubs, and how far the time and date differ. The file is a list of:

```json
{"tournament_id": "<id>", "event_fingerprint": "<from the list>", "basis": "<from the list>", "verdict": "same_tournament", "reason": "<the facts that decide it>"}
```

- `same_tournament`: a person at the club would clearly mean this tournament. The plan then takes the calendar's time and the event is bound as its booking. Give it to one event for each tournament.
- `different_event`: it is clearly something else. The mismatch stays.
- `unsure`: the facts do not settle it. The mismatch stays; ask the club.

A verdict is reused until the event or the tournament changes, and then the case is open again. It overrides no rule: another host, another age group in the title, an event that the calendar's own id ties to another tournament, a pinned club time and a real clash are still refused or left for review. An event on another date is never followed automatically. Tell the operator, and move the tournament with `season move` when they agree.

## Planned tournaments without booking

A planned tournament absent from a worksheet or calendar is a **follow-up**, not automatically cancelled. Check source coverage, other booking evidence, club response, approval/lock, accepted constraints, and whether the tournament is merely proposed. Do not label it booked. When reliable host/operator evidence explicitly establishes that ice is unavailable and the event will not occur, classify as cancellation rather than postponement; load `tournament-maintenance.md`, preview participant/host/distribution consequences, and use the supported canonical cancel/removal lifecycle. Preserve durable ID, reason, evidence and history; remove from active/public upcoming plan through the canonical projection, not file deletion. If no supported action exists, report the capability gap. A proposed event may otherwise remain visibly proposed under the actual publication policy.

## Calendar tournaments missing from the plan

`season booking-status` asks whether planned tournaments have calendar evidence. This audit asks the reverse: is every tournament event in the club calendars accounted for by the plan?

```bash
scripts/rvv-miniputt season audit-calendar-completeness --season <season> --refresh
scripts/rvv-miniputt season audit-calendar-completeness --season <season>
```

`--refresh` force-refreshes every configured source into a temporary directory and audits that scrape. It writes no canonical state, so it can run before deciding on `season refresh-calendars`. Without it, the audit reads the stored canonical evidence and shows its age; evidence older than `RVV_CALENDAR_STALE_HOURS` (default 24) cannot give a complete verdict. A changed source configuration is refused; review it with `season refresh-calendars --dry-run`. Add `--json` for the versioned report.

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | `COMPLETE` | Every calendar tournament event is matched and every configured source is fresh and proven to cover the remaining season. |
| 1 | `INCOMPLETE` | At least one ambiguous or unmatched event needs review. |
| 2 | `NOT_CHECKABLE` | Nothing unexplained was found, but a source or an unlabelled booking prevents the conclusion, or the audit could not run. |

Every event has one disposition and a reason:

- `matched_to_plan`: an accepted association, or the only tournament in that slot. `tournament_ids` names it. This is not a booking confirmation.
- `ambiguous`: plausible plan tournaments exist, but ownership is unproven, for example a moved date, two events for one tournament, or an accepted booking whose event was retitled. Resolve it through the booking workflow.
- `unmatched_calendar_event`: looks like a tournament and nothing active accounts for it. `corresponds_only_to_cancelled_tournament` means the ice is still in the calendar for a cancelled tournament.
- `not_rvv_tournament`: ruled out by a stated rule, or by a recorded review (`reviewed_as_unrelated`). Glance at the competition titles that the text output lists by name.
- `not_checkable`: the source is unusable, or a tournament-length weekend booking has no label.

Events before `--as-of` (default today) are listed and counted separately and do not affect the verdict. Ask the club about an unmatched event; do not create, move or cancel a tournament from this audit alone. When the operator or the club says that an event is unrelated, record it with the fingerprint the audit prints, so it is not reported again:

```bash
scripts/rvv-miniputt season review-calendar-event --season <season> --event <fingerprint> --reason "<why>" --actor "<who>" --dry-run
```

Run it again without `--dry-run` to store it. It changes no tournament. It covers only that exact event: when the club changes the time, date or title, the audit reports it again. `--withdraw` undoes it. An event matched to a tournament cannot be ruled out, and an event seen only with `--refresh` must first be stored with `season refresh-calendars`. A recurring club title is better handled with a reviewed classification rule in the club registry. An age-group session shorter than the age group's tournament time, or on a weekday, is read as training unless its title names a tournament.

## Explicit complete-host-calendar reconciliation

Generic calendar absence remains a follow-up, not cancellation proof. A host/operator may, however, explicitly confirm that **all feasible tournament ice times have already been placed in a specified host calendar and that unplaced tournaments cannot take place there**. This is scoped operational evidence of infeasibility, not a global assumption about other clubs or future refreshes. Record who confirmed it, the host, calendar scope, season, date and source reference; verify that the assertion still applies to the current source revision.

Before classifying an unmatched tournament as unplaced, independently inspect the live host calendar and perform a fresh repository-owned scrape/refresh. Prove full relevant date-range and venue coverage, compare raw source events with normalized events and canonical associations, and inspect event details; a healthy scrape status or confidence score alone is insufficient. Fix extraction errors and repeat assessment rather than drawing a negative conclusion from bad data. Compare plausible candidates semantically, including Norwegian titles/abbreviations, age groups, host, venue, shifted start/end, duration, same-day nearby events, series and entries representing multiple tournaments. A title or exact-interval mismatch alone does not disqualify a match; an overlapping wrong-age league game alone does not establish one. Check existing event ownership and accepted booking assertions. Produce a per-tournament candidate/evidence report with event IDs, evidence for/against and reasons, including the source fingerprint.

Confirm a uniquely supported match through the canonical booking workflow at the actual interval. Keep plausible ambiguity or conflicting accepted evidence in explicit review; do not fabricate event ownership or cancel it. When exhaustive matching against a complete, trusted calendar yields no defensible match **and** the scoped host/operator completeness assertion explicitly says unplaced events cannot occur, that combination is sufficient cancellation evidence. Do not demand a redundant per-tournament host response merely because the event is absent. Preview roster, hosting, distribution and publication consequences and apply the authorized canonical cancel lifecycle, preserving durable ID, reason, evidence and history. Do not delete JSON rows directly, replan other tournaments or infer permission to publish. If the supported command cannot express the authorized decision, identify and fix the narrow capability gap with tests instead of silently changing state or refusing the operator's decision.
