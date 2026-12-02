# Offline HTML bundle (local export and manual-share ZIP)

For a second operator without Git/GitHub: produce a self-contained folder (and/or
a ZIP) from the current approved canonical season, then embed it in WordPress or
send it to colleagues. **Local export is never publication.** It does not push,
does not touch GitHub Pages or WordPress, does not replan and does not change
canonical season state. The legacy gh-pages adapter is unchanged.

## Operator workflow

```sh
# 1. (only if the season says a fresh export is required) clear the latch once:
rvv-miniputt season export --season 2026-2027

# 2. build the offline bundle into a folder you choose, and/or a ZIP:
rvv-miniputt season export --season 2026-2027 \
    --bundle-dir ~/Delt/sesong-2026-2027 \
    --bundle-zip ~/Delt/sesong-2026-2027.zip
```

The command prints one JSON report; exit code 0 means `status: ok`, 1 means
`status: refused` with `reasons` and **nothing delivered**. Options:
`--bundle-locale nb-NO|nn-NO|en-US` (default `nb-NO`) and
`--allow-finding <substring>` to acknowledge a reviewed secret-scan false
positive.

## What authorizes a bundle (and what refuses it)

Composed from existing boundaries, in order (`tournament_scheduler/pipeline/local_bundle.py`):

1. **Readiness** – refused when canonical state `requires_fresh_export` (run the
   ordinary `season export` first).
2. **Canonical effective projection** – the strict Stage 4 render is run through
   the read-only presentation-only regeneration contract: the canonical revision
   must be unchanged across the render and export parity (XLSX/CSV/ICS/HTML/Spond
   against that revision) must PASS.
3. **Privacy** – the same sanitizer as Pages publication: public filename
   allowlist (no `review_packets/`, evidence bundles or per-club Spond), secret
   scan, XLSX safety inspection, contact/path redaction, disabled links to
   excluded files. A finding refuses the bundle.
4. **Offline integrity** – files are renamed to Norwegian names, every reference
   is rewritten, and the bundle is refused if any relative link dangles or any
   remote subresource is present.

Approval counts (approved/stale) are recorded in `bundle_manifest.json`; they
do not gate local sharing (publication readiness stays gated and opt-in).

## Delivered files

`sesjonplan.html`, `rapport.html`, `sesjonplan.xlsx`, `sesjonplan.csv`,
`sesjonplan.ics`, `sesjonplan_spond.xlsx`, … (nn/en variants via
`--bundle-locale`) plus `bundle_manifest.json` (season, canonical revision,
export fingerprint, SHA-256 per file). The ZIP holds the same bytes plus a
`README.md`.

## Atomic writes

The folder is staged, then swapped in with renames; the previous bundle is kept
until the new one is in place. A non-empty folder that is not a previous bundle
is never overwritten. The ZIP is built in a temporary file and installed only if
every file passed its hash check.

## WordPress / iframe

Upload the unzipped folder to any static location and embed the season page:

```html
<iframe src="https://example.org/sesong/sesjonplan.html" title="Sesongplan"
        style="width:100%;border:0" height="1400"></iframe>
```

When framed the page sets `rvv-embedded` on `<html>` and hides its navbar (the
host page owns navigation); it never navigates the parent. Opened directly it
keeps relative navigation between pages. Everything is inline: no network is
needed.

## Evidence

- `tests/test_local_bundle_cli.py` – frozen promoted season: stale refusal,
  dir + ZIP byte parity, canonical state byte-unchanged, locales, foreign
  directory protection, parity-gated refusal.
- `tests/test_local_bundle_browser.py` (integration) – Chromium loads the
  unzipped bundle in an iframe: embedded mode, no parent navigation, no page
  errors, only `file://` requests, standalone relative navigation.
- `tests/test_offline_bundle_e2e.py`, `tests/test_html_escaping_privacy.py` –
  the formatter/destination layer (script-safe embedded JSON, links, atomicity).
