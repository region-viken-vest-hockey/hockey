# RVV Miniputt: calendars

Generate the calendar/source report with:

```bash
scripts/rvv-miniputt calendars <user-args>
```

Fallback only if needed:

```bash
python3 -m tournament_scheduler.cli.rvv_cli calendars <user-args>
```

Refresh one club's canonical calendar evidence without contacting other clubs:

```bash
scripts/rvv-miniputt season refresh-calendars --season 2026-2027 --club Kongsberg --dry-run
scripts/rvv-miniputt season refresh-calendars --season 2026-2027 --club Kongsberg
```

While the calendars are fetched, one line for each finished, blocked or failed source
is written to stderr, and a status line every 15 seconds when a source is slow. Another
process can read the same facts from `stage2_progress.json` in the work directory. This
is progress only: the refresh result decides whether a source can be trusted.

A real refresh then makes the plan follow the new evidence (`season follow-calendar`)
and prints each adjusted time and each case left for review; see
`season/calendar-conflicts.md`. The dry run does not include that step. Then judge the
events that no rule could read (`season judge-calendar-events`); see
`booking-missing-events.md`.

Review the dry-run evidence, verification and reconciliation consequences before
committing. The scoped operation preserves other clubs' canonical evidence and
promoted source policy. `--accept-source-policy-change` accepts drift only for
the selected club; `--allow-missing-sources` retains the existing explicit
fail-safe override for a blocked/missing selected source.

After any refresh, run the source-health capability before trusting the result:

```bash
scripts/rvv-miniputt sources status
```

This reads the fresh Stage 2 checkpoint and flags, per source: reachability/
block state, event count vs. expectation, cache age, duplicate-heavy output,
a scraper that fabricates a fallback start-time/duration instead of parsing
one from the source (every event landing on an identical duration and a
literal midnight start is the fingerprint of that bug, not a real booking
pattern), and -- for clubs whose registry entry documents a shared feed
covering more than one physical arena -- events an existing per-club
classifier tags as a non-schedulable arena alias, which need club/operator
confirmation rather than a guessed include/exclude. Report where the
refreshed output was written and surface every `warning`/`blocked` result
that requires follow-up. Source-validity policy belongs in
`.agents/skills/rvv/SKILL.md` and repository code, not in a harness adapter.

## Refresh from a cloud session

A refresh, export and publish can run in a cloud session without the operator's computer:

- Install as in `docs/ci.md`: a `venv` with `requirements.lock`, then the repository with
  `--no-deps -e .`. Run `git fetch --unshallow origin main` in a shallow clone, because an
  export needs the full history.
- A missing Playwright browser is not a problem when the machine provides Chromium under
  `PLAYWRIGHT_BROWSERS_PATH`.
- The network must allow the host of every source URL and the hosts those pages load the
  calendar from: `embed.styledcalendar.com` for Jutul, and `outlook.office365.com`,
  `outlook.cloud.microsoft` and `res.public.onecdn.static.microsoft` for Kongsberg. If a
  source is `BLOCKED`, check for refused hosts first.
- Export and publish in the same session. Git ignores some exported pages, so a clone does
  not have the complete export.

## Resume `operate` after a refresh

A real `season refresh-calendars` records a new canonical revision and can
modify tracked season files and create a new evidence snapshot. The Git gate
still refuses dirty tracked files or index changes (`local_changes`); it does
not infer that a canonical diff is safe because it came from a refresh.

1. Run the refresh above, then recheck the refreshed revision with
   `scripts/rvv-miniputt season booking-status --season <season> --host-club <club>`.
   A dry run previews consequences but does not write fresh evidence for
   `booking-status` to read.
2. If authorized to save the refresh in Git, review `git status --short
   --untracked-files=all` and `git diff HEAD -- season/<season>/`, including
   separately inspecting any new evidence snapshot listed by status. Create a
   dedicated branch from the operation's current `main` with `git switch -c
   <calendar-refresh-branch>`, retaining the changes. Stage only the reviewed
   refresh paths, including the new snapshot, check `git diff --cached`, and
   commit and submit the refresh for the normal PR review. Keep unrelated edits
   and generated exports out of that commit. This is an explicit operator Git
   workflow, not a recovery action performed by `operate` or its gate.
3. After the reviewed commit reaches `origin/main`, the operator can return to
   clean local `main` and rerun `make operate-preflight`. Resume only on
   `READY` with the new `workflow_version`. A local-only commit does not satisfy
   the gate. If review or authorization is missing, preserve the changes and
   report the blocker rather than committing or discarding them to pass preflight.
