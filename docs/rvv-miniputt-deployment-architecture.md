# RVV Miniputt runtime and publication architecture

This document describes how RVV Miniputt is actually run and published today. It is not a future hosting proposal.

## Current deployment model

RVV Miniputt does **not** require an always-on backend, database, queue, worker service, or dedicated web application.

The supported operating model is:

```text
maintainer/agent/CI checkout
        ↓
repository CLI / Make targets
        ↓
local generated state (.pipeline/)
        ↓
review/export snapshot (export/<timestamp>/)
        ↓
public-bundle preparation + privacy checks
        ↓
explicit approval
        ↓
GitHub Pages (gh-pages branch)
        ↓
WordPress links/embeds
```

The season planner is therefore deployed as **versioned repository code plus static published output**, not as a continuously running service.

## Execution environments

The same repository capabilities can be invoked from:

- a normal local shell;
- an interactive agent harness (Claude Code, Codex, ChatGPT, OpenCode, Pi or a future adapter) that registers the shared `operate` entry point as a thin command/instruction transport;
- GitHub Actions where the workflow is suitable for headless execution.

Environment-specific adapters must call the same repository capabilities and must not become independent policy engines.

Browser/MFA-dependent source recovery may require a local interactive session. Recovered data returns through repository validation before it is trusted.

## Local state

`.pipeline/` is generated runtime state and may contain:

- stage checkpoints;
- scraped source cache/provenance;
- run manifest and structured capability results;
- operator questions/answers;
- logs and fingerprints.

It is intentionally not committed as documentation or as the authoritative planning input.

## Export state

Stage 4 writes a timestamped review/export bundle under `export/`. The bundle may include HTML views, Excel/CSV/iCal downloads, Spond material, per-club review packets, and supporting generated views.

The export bundle is review material. It is not automatically public.

## Public bundle

Publication creates a separate public snapshot from the export directory. The public-bundle step:

- copies only explicitly allowed public files/directories;
- excludes private/review-only artifacts such as per-club review packets and their per-club Spond exports by default, while the two season-level Spond workbooks (`season_plan_spond.xlsx` and `season_plan_spond_games.xlsx`) are copied so the season plan offers downloadable Spond import material; the public game attachment is generated from an approved schedule-field schema and never includes internal cancellation reasons;
- validates the whole allowlisted XLSX package (not just cell values) and blocks the bundle on non-structural parts such as comments, hyperlinks, drawings, custom XML, external links, embeddings or macros, as well as hidden sheets, formulas and sensitive cell/metadata values, because text redaction cannot sanitize a binary workbook and private text can hide in non-cell parts;
- rejects unknown/unapproved file types;
- checks included text for likely sensitive material;
- redacts local paths/contact data where supported;
- never needs to recognise a private name: calendar event titles are cleaned before they reach any export. `booking/public_titles.py` keeps only known sports, booking and club words and replaces the rest with `[skjult]`, both when calendars are read and when stored evidence is used. To show a hidden word, such as a new opponent, add it to the list there, but never a word that can be a personal name;
- records a privacy report;
- blocks publication when a finding requires human review.

This separation is deliberate: **raw export != public site**.

## GitHub Pages layout

The publication code manages static Pages snapshots on the `gh-pages` branch, including the current `latest/` view and retained run/history material needed for verification/rollback. A public `history/` page lists every publish and rollback newest first, marks the current run, and links each entry to its immutable `runs/<run-id>/` snapshot; it is generated from the `gh-pages` commit log by `pipeline/pages_history.py`, and verification checks it.

Each season publication in that list also links a change page, `history/changes/<publication time>/`, showing added, removed, cancelled, resumed and changed tournaments. `publication/public_changes.py` projects the retained publication evidence through an allowlist of public facts; `pipeline/publication_changes_view.py` renders it and `pipeline/publication_change_pages.py` writes the pages. Notes, free-text reasons, actors, request ids and fingerprints are never shown; known reasons and sources become fixed labels.

Evidence names the pushed commit, so it is retained only after the push. The page for the publication being made is therefore rendered before the push from the evidence owner's own published-to-canonical comparison at the verified revision, the same comparison the seal retains afterwards. Every later publish or rollback rewrites all change pages from the retained evidence in the checkout it runs from. Missing, damaged or unrenderable evidence never stops a publication: an existing page is kept, and a publication without a page is listed as "Ingen detaljer lagret".

Canonical season publication fails closed unless the written `season_plan.html`, cancellation companion, `season_plan.xlsx`, and `season_plan_spond.xlsx` bytes reconstruct equivalent operational projections. The Spond workbook deliberately excludes cancelled tournaments; its import rows must otherwise contain exactly one row per active participant. The same repository-owned verifier can inspect the current remote `gh-pages:latest/` bytes without rebuilding or republishing:

```bash
scripts/rvv-miniputt export-parity --published --season 2026-2027
```

The diagnostic reports mutual artifact parity separately from freshness against current canonical state, because a published bundle can be internally consistent but stale, or claim the current revision while its bytes diverge.

WordPress should point to or embed these generated views. Do not maintain a second manually edited copy of the schedule in WordPress.

The registered-team and activity-calendar workflows also stage a complete Pages snapshot before publishing so updating one view does not remove unrelated published content.

## Publication safety

Public writes are explicit operations. Normal planning commands do not publish.

Typical flow:

```bash
make publish-preview
make publish CONFIRM_PUBLIC=1                  # shows what changes, then asks
make publish CONFIRM_PUBLIC=1 CONFIRM=<code>   # without a terminal: confirms the shown changes
make verify-publish
```

Rollback is also explicit:

```bash
make publish-history
make rollback RUN_ID=<id> CONFIRM_PUBLIC=1
```

## Ownership and recovery

The technical runtime is intentionally simple, but access ownership still matters. GitHub, Pages, Microsoft 365, WordPress, Spond, calendar-source accounts and recovery paths should not depend on one maintainer's undocumented personal access.

See [`ownership-and-handover.md`](ownership-and-handover.md) for the operational ownership and emergency-recovery procedure.

## When a hosted service would be justified

A dedicated frontend/worker/storage architecture should only be introduced if the operating model changes materially—for example concurrent users/runs, routine unattended scheduling, or a requirement for a web upload/status application. That is not required by the current repository and should be treated as a new architectural decision rather than assumed future state.
