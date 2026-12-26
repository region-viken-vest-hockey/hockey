# RVV Miniputt input formats

## Canonical input

Root `input.xlsx` is the standard season-planning input, and the only one that RVV Miniputt maintains. A region without that workbook can use a directory of CSV files instead (see [Season input as CSV files](#season-input-as-csv-files)). JSON is used internally for checkpoints, caches, manifests, decisions, and exports; organizers should not maintain a parallel root JSON configuration.

This document describes the **canonical workbook contract**, not every legacy alias that old parser code may still recognize. Compatibility code must not be treated as permission to add obsolete fields back to `input.xlsx`.

Input parsers turn older camelCase names (such as `parallelGames` or `maxHostingDeviation`) into the canonical snake_case fields and warn about each one. Later stages read only the canonical names. `tournament_scheduler/planning/config_contract.py` owns the list of older names, the defaults and the versioned configuration that Stage 1 hands on, including where each value came from. JSON and YAML roster files are deprecated compatibility input.

## Season input as CSV files

`run --input <directory>` plans from CSV files instead of the workbook:

| File | Columns |
|---|---|
| `settings.csv` | `felt`, `verdi`, as in `Innstillinger` |
| `age_groups.csv` | as in `Aldersgrupper` |
| `sources.csv` | `name`, `type`, `url`, as in `Kilder` |
| `teams.csv` | `club`, `label`, `age_group` |

- Ice times are entered with `sources set-ice-time` or read from a calendar in `sources.csv`. `allocations.csv` and `bookings.csv` are refused, because planning does not use them.
- A changed file makes the plan stale, as a changed workbook does.
- One problem refuses the whole directory and names the file and row. An unknown CSV file, column or setting is also refused.
- Date preferences (`Datopreferanser`), participant pools (`Deltakerpooler`) and the setting `vekt_cap` are only read from the workbook. A season that needs them must use the workbook.

A new region sets `RVV_CLUBS_FILE` (see [Clubs and rinks of another region](#clubs-and-rinks-of-another-region)) and then runs:

```bash
scripts/rvv-miniputt registrations import teams.csv --supplied-by "<role>" --list season-input/teams.csv --dry-run
scripts/rvv-miniputt registrations import teams.csv --supplied-by "<role>" --list season-input/teams.csv --apply --reviewed-token <token>
scripts/rvv-miniputt sources set-ice-time ...   # for each club, see "Ice times entered by hand"
scripts/rvv-miniputt run --input season-input
```

## Workbook sheets

### `Innstillinger`

Two columns: `felt`, `verdi`.

Canonical settings:

| felt | Status | Meaning |
|---|---|---|
| `start_date` | Required | Season start, `YYYY-MM-DD`. |
| `end_date` | Required | Season end, `YYYY-MM-DD`. |
| `vekt_cap` | Optional | Caps absolute `preferanse_vekt` values so date preferences cannot dominate scoring unintentionally. |
| `max_hosting_days_per_month` | Optional | Soft cap on distinct hosting days for one club in one month. When omitted, this additional monthly cap is disabled. |

`deltakelser_per_lag` / workbook-level `target_tournament_count` are **not part of the canonical workbook anymore**. Participation targets belong per age group in `Aldersgrupper`.

The parser may temporarily retain compatibility with old workbook keys while old fixtures/migrations are cleaned up. Do not rely on those fallbacks for production planning.

### `Aldersgrupper`

One row per active age group. Canonical columns:

- `age_group`
- `parallel_games`
- `round_length_minutes`
- `rounds_per_tournament` (optional)
- `ice_time_minutes`
- `deltakelser_per_lag_før_jul`
- `deltakelser_per_lag_etter_jul`
- `preferanse_vekt` (optional)

The before/after participation values are the operator-facing participation configuration for that age group. Both halves should be present for every active age group; do not replace them with a season-wide global target.

English aliases such as `target_tournament_count_before_christmas` / `target_tournament_count_after_christmas` may be accepted for compatibility, but the Norwegian column names above are the canonical RVV workbook vocabulary.

`round_length_minutes` means actual round/game length. `rounds_per_tournament` means how many rounds are actually played in each tournament for that age group; omit it to keep the existing complete round-robin behavior. When `rounds_per_tournament` is set, Stage 1 requires a positive integer, the generator builds that many rounds directly, and same-physical-club matchups are avoided whenever a zero-same-club schedule is feasible.

`parallel_games` and `rounds_per_tournament` are independent dimensions. `parallel_games` sets the normal tournament participant capacity: `2 x parallel_games` teams can play simultaneously in one round, so that is the normal full-capacity cohort size. `rounds_per_tournament` only says how many rounds/games that cohort plays and is never inverted into a round-robin participant count. A tournament does not need to be a complete round robin, so when `rounds_per_tournament < 2 x parallel_games - 1` it is a deliberate limited-opponent schedule (for example U8 with 4 parallel games and 5 rounds is 8 teams / 20 games / 5 games per team, not a 6-team complete round robin). If the complete registered pool for an age group is smaller than `2 x parallel_games`, the effective shape adapts to the real teams and may reduce the effective round count when that many unique-opponent rounds are impossible; explicit exact-size overrides such as the U12/JU12 four-team rule still take precedence.

`ice_time_minutes` is the **total hall/arena ice booking window** for the age group, expressed as an integer number of minutes to avoid Excel time-format ambiguity. It is not a game-time base to which the planner may add more minutes. The value must already cover the complete tournament occupancy that RVV expects to book: played rounds, normal round/changeover time, ice preparation/maintenance and other event overhead. Stage 1 requires a positive `ice_time_minutes` value for every active age group; new age groups must be given an explicit operator-approved value.

Tournament occupancy/end-time calculation is canonical:

```text
tournament_occupancy_minutes = ice_time_minutes
```

Game-format timing is a **separate minimum-feasibility check**, not extra occupancy added to the booking:

```text
minimum_playing_requirement = number_of_rounds * (round_length_minutes + 5)
ice_time_minutes >= minimum_playing_requirement
```

The 5 minutes per round is the normal transition/changeover allowance. When `rounds_per_tournament` is configured, Stage 1 should reject a configured booking window that cannot fit the configured format; final/candidate verification must also check the actual generated round count because effective tournament shape may reduce the number of rounds. Any governing minimum booking allocation (for example NIHF's two-hour floor for the applicable U7–U11 3v3 series rounds) is an additional independent lower bound; it must not be implemented by adding minutes to `ice_time_minutes` after the fact.

Slot search, external-calendar conflict detection, arena overlap checks, optimizer feasibility and every export must use the same `ice_time_minutes` occupancy interval. A code path that adds a per-round buffer on top of `ice_time_minutes` violates this contract.

A promoted tournament instance whose host explicitly confirms a different real window may carry a decision-only per-tournament override recorded with `season set-ice-time-minutes` (and released with `season clear-ice-time-minutes`) in the canonical `ice_time_minutes_overrides` overlay. The override replaces the age-group default for that one instance only, is projected into the verification problem, and must satisfy the same `minimum_playing_requirement` and governing-booking lower bounds as the configured age-group value. Arena overlap verification, `confirm-calendar-booking` interval coverage and export/projection end times all resolve the override through the canonical occupancy owner, so the whole season still describes one interval per tournament.

Migrated 2025–2026 `Istid` values are historical booking-window evidence used when establishing the configuration; they are references to review, not "base ice" values that receive another automatic round buffer.

For 2026–2027, RVV deliberately keeps the longer windows that the published plan/clubs effectively used. The difference between the game-format minimum and `ice_time_minutes` is **intentional operational headroom**, not unused planner slack. It may be used for preparing/resurfacing the ice (including Zamboni time), placing/removing dividers and goals, getting teams on/off the ice, small delays, and other event turnover. That headroom is already part of the booked interval and must never be added again by a planner/export path.

U7/JU7, U8/JU8, U9, U10/JU10 and U11 also have a 120-minute governing minimum per series round. That minimum applies only when searching for an empty slot to place a tournament; it is never relevant when comparing planned tournaments against booked ice time or calendar evidence (booking status and calendar refresh do not report it). The approved 2026–2027 booking windows (and the values root `input.xlsx` should carry) are:

| Age group | `ice_time_minutes` | Format minimum | Intentional operational headroom |
|---|---:|---:|---:|
| U7 | 155 | 100 | 55 min; also exceeds the 120-minute governing floor |
| U8 | 155 | 100 | 55 min; also exceeds the 120-minute governing floor |
| JU8 | 155 | 100 | 55 min; also exceeds the 120-minute governing floor |
| U9 | 155 | 100 | 55 min; also exceeds the 120-minute governing floor |
| U10 | 140 | 100 | 40 min; also exceeds the 120-minute governing floor |
| JU10 | 140 | 100 | 40 min; also exceeds the 120-minute governing floor |
| U11 | 140 | 100 | 40 min; also exceeds the 120-minute governing floor |
| U12 | 100 | 60 | 40 min |
| JU12 | 100 | 60 | 40 min |

Do not reduce these values merely because the nominal rounds fit in less time. A shorter window is a new operator policy decision and may also conflict with ice already booked from the published season plan.

When `Aldersgrupper` is present, its rows define the declared age groups used to validate `Lag` and age-group-specific configuration.

### `Lag`

Canonical columns:

- `club`
- `label`
- `age_group`

Do not add a normal per-team `target_tournament_count` override. Normal participation policy belongs to the team's age group through the before/after fields in `Aldersgrupper`. A future exceptional team-specific policy should be introduced explicitly and reported as an operator exception rather than hidden in the standard roster schema.

Empty rows are ignored. Duplicate `label` values may exist across different age groups, but not as duplicate team identities within the same age group.

### `Deltakerpooler` (optional)

This internal sheet explicitly declares sibling labels whose participant load can rotate within one club and age group. Canonical columns are:

- `club`
- `age_group`
- `pool_id`
- `team_label`

Use one row per sibling label and repeat the same `pool_id` for every member. A pool needs at least two labels, and every label must exist in `Lag` with the same club and age group. Merely registering multiple teams never implies rotatability. The declaration is normalized into `rotatable_participant_pools` in the promoted, revision-bound planning problem; participant consequence analysis then reports both exact-label diagnostics and distributable pool-level spacing/coverage. Hosting responsibility and hosting fairness are not changed by this declaration.

### Reviewed SharePoint registration exports

`input.xlsx` remains the controlled planner input, but `Lag` can be rebuilt from a reviewed SharePoint List export so volunteers do not copy registrations manually.

Supported interchange formats:

- CSV (`.csv`, UTF-8/UTF-8-BOM)
- Excel (`.xlsx` / `.xlsm`, first worksheet)

Required source fields and common aliases:

| Canonical field | Typical aliases | Meaning |
|---|---|---|
| `sharepoint_id` | `SharePoint ID`, `Item ID`, `ID`, `list_item_id` | Stable identity for audit/duplicate detection. |
| `club` | `club`, `Klubb`, `Forening` | Must resolve to a controlled club identity. |
| `label` | `Lag`, `Lagnavn`, `team label`, `team_name`, `label` | Team label written to `Lag.label`. |
| `age_group` | `Aldergruppe`, `age group`, `klasse` | Must be declared in `Aldersgrupper` when that sheet is used. |
| `status` | `Status`, `approval_state`, `Godkjenningsstatus` | Determines whether the registration becomes active. |

Accepted active statuses are `approved`, `current`, `active`, `accepted`, `godkjent`, `aktiv`, and `gjeldende`. Rejected statuses include `rejected`, `withdrawn`, `duplicate`, `incomplete`, `avvist`, `trukket`, `duplikat`, and `ufullstendig`.

Unknown statuses, missing required fields, unknown clubs/age groups, duplicate SharePoint IDs, and duplicate team identities block import with actionable errors. Contact/comment fields may exist in the private SharePoint export but are not copied into the planning workbook or public output.

```bash
scripts/rvv-miniputt registrations validate registrations.csv --input input.xlsx
scripts/rvv-miniputt registrations export registrations.csv --input input.xlsx --output input.updated.xlsx --dry-run
scripts/rvv-miniputt registrations export registrations.csv --input input.xlsx --output input.updated.xlsx
```

The export copies the controlled workbook and replaces only `Lag`. `Innstillinger`, `Aldersgrupper`, `Kilder`, `Datopreferanser`, and other administrative sheets remain controlled data. A non-dry-run import writes `input.updated.registrations.audit.json` with source fingerprint, included SharePoint IDs, and the diff summary.

### Where the registered-team list comes from

`inputs/registrations/registered-teams.csv` is always a complete list, and one source owns it. `source-state.json` beside it records the owner and the fingerprint of the list.

- **SharePoint** owns the RVV list. The sync replaces it.
- **A file** owns the list after `registrations import`. The state also records the file name, who supplied it, when, and the previous source.

```bash
scripts/rvv-miniputt registrations import teams.csv --supplied-by "<role>" --dry-run
scripts/rvv-miniputt registrations import teams.csv --supplied-by "<role>" --apply --reviewed-token <token>
scripts/rvv-miniputt registrations set-source sharepoint --dry-run
```

The file needs `club`, `label` and `age_group` for every team. Teams that are not in it leave the list. Other columns are ignored. A bad row refuses the whole file and is named by its line in the file. The same team under two names of one club is a bad row. The dry run shows added and removed teams and gives the token that `--apply` needs.

Nothing is written when a change is refused:

| Code | Meaning |
|---|---|
| `wrong_source` | Another source owns the list. Use `--take-over` to let a file replace SharePoint, or `set-source sharepoint` to give the list back. |
| `unrecorded_edit` | The list was edited by hand and no longer matches its record. |
| `older_snapshot` | The list is older than the one it would replace. |

An import never changes a promoted season. Use `season add-registered-team` or the withdrawal commands for that.

### `Kilder`

Columns:

- `name`
- `type`
- `url`

Empty rows are ignored and sources with empty URLs are dropped, except the types `fixed_allocation` and `manual_ice_time`, which need no URL. This is the normal place to declare calendar sources consumed by Stage 2.

#### Ice times entered by hand

Use the type `manual_ice_time` for a club without a readable calendar. Write the club's ice times in a CSV or XLSX file with the columns `date`, `start` and `end` (for example `2026-10-10,10:00,14:00`). An optional `kind` column holds `available` (the default) or `blocked`, and an optional `venue_id` column must name the club's rink. Then save the file:

```bash
rvv-miniputt sources set-ice-time --club Skien --file skien.csv --from 2026-09-01 --to 2027-03-31 \
  --entered-by "Skien IHK" --complete --valid-until 2027-03-31
```

- `--complete` confirms that the list holds all ice the club offers in the period. All other time is then unavailable, and a confirmed empty list means that the club offers no ice.
- Without `--complete`, or after `--valid-until`, the club needs review and is not used as available. Missing ice times stop Stage 2 like a blocked calendar.
- One bad row rejects the whole file. `--dry-run` checks the file and shows what would change.
- Saving again replaces the list. The next run reads it directly, never from the calendar cache. Existing bookings and approvals are not changed.
- The files are stored in `ice_time/`. The setting `ice_time_dir` in `Innstillinger` names another directory; pass the same one with `--ice-time-dir`.
- Two saved lists that disagree about the same rink and day are reported as a contradiction for a person to settle.

#### Clubs and rinks of another region

The program knows the clubs and rinks of Region Viken Vest. Another region names its own in a CSV file, and sets `RVV_CLUBS_FILE` to the path of that file before every command:

```csv
club,arena,aliases,former_arenas,other_arenas,latitude,longitude
Nord,Nordhallen,Nord IK;Nord Ishockey,Gamlehallen,,60.39,5.32
Nord Vest,Vesthallen,,,Vest Arena,60.47,5.20
```

- `club` and `arena` are required. The other columns are optional. A list uses `;` between the names.
- The file replaces all built-in clubs, with their calendar rules and fixed ice times. Do not set it when you work with a Viken Vest season.
- An arena belongs to one club. `former_arenas` are old names of the same rink. No tournament is planned in `other_arenas`.
- Coordinates are only used for travel distances. Without them the distance counts as 0.
- One problem refuses the whole file, and the command stops. It never falls back to the built-in clubs.
- Enter the ice times by hand (see above), or use a calendar feed (iCal).

### `Datopreferanser`

Columns:

- `fra`
- `til`
- `vekt`

Positive values penalize dates; negative values reward them. Date cells and common date strings are accepted. Preference values beyond `vekt_cap` produce a warning.

## Source-of-truth rules

- Root `input.xlsx`, or one directory of CSV files, is the planner input, never both; there is no parallel operator-maintained JSON config.
- `Lag` contains identities, not hidden scheduling-policy overrides.
- Rotatable sibling semantics must be explicit in `Deltakerpooler`; multiple `Lag` rows alone are not evidence.
- Participation configuration belongs in `Aldersgrupper`, split before/after New Year.
- Registration import replaces only `Lag`; it must not overwrite planning settings.
- Generated output is derived data and should never become a new source of truth.
- If parser compatibility behavior contradicts this canonical workbook contract, treat that as implementation debt to remove rather than documentation to preserve.
