# Offline HTML bundle (local export)

For a second operator without Git/GitHub: produce a self-contained folder
and/or ZIP from the current canonical season. **Local export is not
publication.** It does not push, does not touch GitHub Pages or WordPress, does
not replan and does not change canonical season state. The legacy gh-pages
adapter is unchanged.

## Operator workflow

```sh
# only if the season requires a fresh export: clear the latch once
rvv-miniputt season export --season 2026-2027

rvv-miniputt season export --season 2026-2027 \
    --bundle-dir ~/Delt/sesong-2026-2027 \
    --bundle-zip ~/Delt/sesong-2026-2027.zip
```

One JSON report is printed. Exit 0 = `status: ok`; exit 1 = `status: refused`
with `reasons`, `files: []` and `artifacts_written: []` (**nothing delivered**,
previous outputs untouched). `status: recovery_required` (exit 1) means an
install and its rollback both failed; see *Interrupted installs*.
Options: `--bundle-locale nb-NO|nn-NO|en-US`, `--allow-finding <substring>`.

## What gates a bundle

1. **Readiness latch** (`requires_fresh_export`), re-checked on the same
   canonical snapshot that is rendered.
2. **Strict canonical rendering** by the authoritative `season export` owner,
   read-only; the canonical revision, the approval metadata and the readiness
   flag all come from one snapshot, and parity (XLSX/HTML/Spond against the
   revision and frozen projection) must PASS.
3. **Public privacy sanitizer** (`build_public_bundle`): filename allowlist,
   secret scan, XLSX inspection, contact/path redaction.
4. **Delivered integrity**: after localization the *delivered* files are
   verified again (HTML/XLSX/Spond parity, CSV and ICS against the HTML),
   all mandatory artifacts must exist, links are checked structurally
   (no remote dependency, no dangling link, no `<base>`), and the manifest
   hashes/exact membership are the same for folder and ZIP.

**Booking approval is not a gate.** Approval means a club confirmed or locked
its ice booking; published schedules routinely contain unapproved tournaments.
Approval counts are recorded in `bundle_manifest.json` and belong to the same
canonical revision as the rendered files (`approval_revision`).

## Local export, private sharing, public publication

| Step | What it is | Needed before |
|---|---|---|
| Local export | files on your disk | the gates above |
| Private sharing | sending folder/ZIP to named colleagues | check recipients; the privacy sanitizer already ran |
| Manual public publication | uploading to WordPress / any public site, including an iframe | **public dissemination**: review the exact bundle and `bundle_manifest.json` revision against current canonical state, run the semantic audit, check the privacy report, and obtain operator publication authority. The tool never does this for you. |

## Filenames

One catalog (`tournament_scheduler/pipeline/bundle_filenames.py`) defines names,
README navigation and this table. The README is generated from the installed
mapping for the chosen locale.

| Source | nb-NO | nn-NO | en-US |
|---|---|---|---|
| season_plan.html | sesongplan.html | sesongplan.html | season_plan.html |
| season_plan_report.html | rapport.html | rapport.html | report.html |
| cancelled_tournaments.html | avlyste_turneringer.html | avlysde_turneringar.html | cancelled_tournaments.html |
| season_changes.html | endringslogg.html | endringslogg.html | changes.html |
| manual_schedule.html | manuell_oppfolging.html | manuell_oppfolging.html | manual_schedule.html |
| calendars.html | kalendere.html | kalendrar.html | calendars.html |
| input.html | pameldte_lag.html | pamelde_lag.html | input.html |
| season_plan.ics | sesongplan.ics | sesongplan.ics | season_plan.ics |
| season_plan.xlsx | sesongplan.xlsx | sesongplan.xlsx | season_plan.xlsx |
| season_plan.csv | sesongplan.csv | sesongplan.csv | season_plan.csv |
| season_plan_overview.csv | oversikt.csv | oversikt.csv | overview.csv |
| season_plan_spond.xlsx | sesongplan_spond.xlsx | sesongplan_spond.xlsx | season_plan_spond.xlsx |
| season_plan_spond_games.xlsx | terminliste.xlsx | terminliste.xlsx | schedule_attachment.xlsx |

## Destinations (one install owner)

`tournament_scheduler/application/destinations/bundle_install.py` stages both
outputs on their destination filesystems and validates them before installing
either. If the second install fails, the first is restored; the previous folder
and ZIP stay byte-for-byte intact.

Destination rules: no symlink components, no overlap with canonical storage or
with each other, no existing unrelated file. A target that exists must be an
**owned replaceable bundle**: its `bundle_manifest.json` carries
`owner: rvv-local-bundle-v1`, lists exactly its files, and every hash and size
matches (a folder someone edited, or any directory that merely contains a file
named `bundle_manifest.json`, is refused). ZIP members: no absolute names,
traversal, backslashes, drive letters, Windows reserved names or trailing
dot/space, no duplicate (case/Unicode-folded) names.

### Interrupted installs

Each install keeps a hidden holder `.<name>.bundle-install-*` next to the target
with the backup (`old/`), staged content and `recovery.json` (all participants).
Backups are removed only after install or rollback is complete. If a process
dies or a rollback fails, holders remain and later runs refuse with
`recovery_required`: move each `old/` back to its target (or delete the holder
if the new output is acceptable), then rerun.

## No Git, no network

The canonical render needs neither. A missing Git executable behaves like "not a
repository": no history link in the exported pages. The only Git use in the
render is the optional recovery of a *legacy* published baseline that predates
`schedule_projection` (`infrastructure/canonical_revision_history.py`): it first
reads durable `revisions/<season>/<revision>.json`; without Git and without that
snapshot it returns nothing and the published-baseline guard fails closed
(export refused). It never guesses identity.

## WordPress / iframe

Upload the unzipped folder and embed the season page (after the review above):

```html
<iframe src="https://example.org/sesong/sesongplan.html" title="Sesongplan"
        style="width:100%;border:0" height="1400"></iframe>
```

Framed pages set `rvv-embedded` and hide their navbar. Dynamic values reach the
DOM escaped; adversarial data is covered by the browser tests.

## Evidence

`tests/test_local_bundle_cli.py` (production CLI, frozen fixture, subprocess
without Git/network), `tests/test_bundle_destinations.py`,
`tests/test_bundle_html_and_names.py`, `tests/test_local_bundle_browser.py`
(Chromium, hostile data, offline), `tests/test_html_escaping_privacy.py`.
