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
previous outputs untouched). `status: recovery_required` (exit 1) can mean one
destination committed and another did not, an incomplete outcome receipt, or an
uncertain rollback; see *Interrupted installs*. It does not promise no delivery.
Options: `--bundle-locale nb-NO|nn-NO|en-US`, `--allow-finding <substring>`.
Locale matching is case-insensitive and accepts underscores (`nb_NO`); unknown
locales are errors. Locale/finding options require a bundle destination.
`--presentation-only` and bundle options cannot be combined. Explicit
`--work-dir`, `--export-dir` and `--flat` are rejected in bundle/recovery mode,
even when given their default values: those modes use private staging.
Recovery is destination-scoped: omit `--season`; `--root` still protects the
canonical storage boundary and `--json` is accepted for its JSON receipt.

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
5. **Final freshness check** after all staging and old/new content fingerprinting,
   before installing either: revision unchanged and fresh-export latch still clear.
   Only object-identity checks and renames follow this gate, not tree hashing.
   This is a final read, not a canonical mutation or a lock against later edits.
   Successful dual delivery also reads back both installed manifest revisions.

The manifest includes a public-safe `privacy_review`: sanitizer policy identity,
verdict, inclusion/exclusion/redaction counts, actual acknowledged finding count,
and a separate count of supplied literal acknowledgement patterns. An unused
pattern is not reported as an acknowledged finding. Policy identity is versioned.
It deliberately excludes raw private findings and contacts. External navigation
links are allowed, but remote loading, active data documents, `srcdoc`, `ping`
and external CSS dependencies are refused. Data images are raster formats or
strict geometry-only SVG; arbitrary scripts are not statically proven safe by
this checker. Required Chromium tests exercise the renderer's installed output.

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
either. **Folder and ZIP are independent transactions, not a joint atomic pair.**
If the folder commits and the ZIP then fails, the folder stays new and the ZIP
is restored to old (or absence). The error names committed and failed targets;
recover each destination separately. A failure before any install (privacy,
parity, path policy, staging or final freshness) preserves both previous outputs.

Destination rules: no symlink components, no overlap with canonical storage or
with each other, no existing unrelated file. A target that exists must be an
**owned replaceable bundle**: its `bundle_manifest.json` carries
`owner: rvv-local-bundle-v1`, lists exactly its files, and every hash and size
matches (a folder someone edited, or any directory that merely contains a file
named `bundle_manifest.json`, is refused). ZIP members: no absolute names,
traversal, backslashes, drive letters, Windows reserved names or trailing
dot/space, control characters, Windows-invalid characters, file/directory prefix
collisions, or duplicate (case/Unicode-folded) names, including directory-component aliases
(`Dir/a` versus `dir/b`) and Windows superscript device-name variants. Original
ZIP names are validated before library normalization. The same policy covers
folder delivery. Ownership covers the whole tree: no symlinks, special files or
undeclared empty directories. Destination parents must be operator-controlled,
not writable by adversaries; this is not a hostile-filesystem security sandbox.

### Interrupted installs

Cooperating installs acquire ordered exclusive destination locks before ownership
validation. The small `.<name>.bundle-lock` files persist; kernel locks release
on process death. Do not delete lock files while any installer/recovery is active.
Locks use POSIX flock or Windows byte-range locks. Installation uses Linux
renameat2, macOS renamex_np or Windows no-replace rename; it fails closed if the
platform/filesystem cannot provide the primitive. Linux is covered by the
process-interruption tests; other platform primitives require platform CI.

Each destination keeps its own hidden `.<name>.bundle-install-<transaction>`
holder, independent of the other destination and its parent. `incoming` is staged
content, `previous` is a backup (directory for folder, file for ZIP), and
`journal.json` names exactly this transaction/target/holder, old/new root object
identities, content fingerprints and phase. Journals are fsynced before destructive
steps and before backup cleanup. A matching hash alone never permits deletion:
root object identity must match too. No-replace rename protects backup restoration.
Parent directories and holder contents must not be concurrently modified by
non-cooperating writers. This is cooperative process-interruption recovery, not
an adversarial filesystem protocol. **Power-loss durability is not guaranteed**:
payloads and filesystem rename ordering may not be durable.

| Phase/evidence | Recovery action |
|---|---|
| Empty holder without journal | Remove empty holder under lock (including interruption after journal cleanup) |
| Nonempty holder without journal, malformed receipt, unrelated contents, contradictory/multiple holders | Refuse without deleting evidence; operator reconciliation required |
| Receipt valid but another destination's holder missing | This destination is independent; never infer the other output's outcome |
| Partial/incomplete outcome receipt write | Use this destination's last valid phase; if only prepared is durable, restore this destination; refuse malformed/ambiguous evidence |
| `prepared`, old target existed, `previous` present | Verify backup identity; remove only a matching installed output, restore backup |
| `prepared`, old target existed, no backup | Target must still match old identity; otherwise retain evidence and refuse |
| `prepared`, target originally absent | Remove only matching installed content; never delete foreign content |
| `committed`, new target identity/hash matches | This new output is authoritative; finish cleanup, never restore old backup |
| `rolled-back`, old target identity/hash or original absence matches | Previous output restored; finish cleanup |
| Cleanup interrupted inside previous/incoming deletion | Keep terminal receipt until all payloads are gone; retry cleanup by recorded root identity |
| Cleanup interrupted after journal deletion | Only an empty holder may be removed; a nonempty holder is refused |
| Any ambiguous identity or failed rollback | Preserve target/backup/journal; report `recovery_required` |

Stop other installers, then run recovery for the original destination path
(not the hidden holder):

```sh
rvv-miniputt season export --bundle-recover ~/Delt/sesong-2026-2027
rvv-miniputt season export --bundle-recover ~/Delt/sesong-2026-2027.zip
```

Recovery does not export or change canonical state. It is idempotent; inspect
JSON `action` and require `leftovers: []`. If destinations are in different
parents, run recovery for **both**, in either order: they have independent
receipts and outcomes. Either holder may already be fully cleaned; recovery for
that destination returns `action: none` and does not change the other output. If recovery refuses uncertain
content, preserve all listed holders and reconcile it manually with the operator;
do not blindly move/delete backups. Successful delivery with cleanup failures
returns `cleanup_incomplete` paths. Any pending holder blocks a new install
until explicit recovery; install never silently settles another operation.
The public `recover(destination, canonical_root=...)` and the CLI use the same
pre-write path policy as installation. Canonical destinations are refused before
creating locks or reading/deleting recovery holders.

## No Git, no network

The canonical render needs neither. A missing Git executable raises a typed
Pages error; optional history-link readers catch it and omit links, while
publication callers fail closed. A missing working directory is a different
filesystem error, not evidence that Git is unavailable. The only Git use in the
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
