# Offline HTML bundle (local export and manual-share ZIP)

The local bundle is a first-class output. It is not publication: exporting
never publishes, never pushes to GitHub Pages and never writes to WordPress.
The legacy GitHub Pages adapter stays supported separately.

## What you get

`ExportOrchestrator` (`tournament_scheduler/application/export/orchestrator.py`)
renders one approved plan through the existing formatters and delivers the same
byte-identical artifacts to either target:

- `export_to_local(plan, output_dir, ...)` writes a directory.
- `export_to_zip(plan, output_path, ...)` writes one ZIP for manual sharing,
  with a `README.md` (Norwegian by default) listing the files.

Artifacts use localized names (`nb-NO` default, `nn-NO`, `en-US`), for example
`sesjonplan.html`, `sesjonplan_report.html`, `sesjonplan.xlsx`,
`sesjonplan.csv`, `sesjonplan.ics`. The names are produced by
`application/formatters/filenames.py`.

## Offline and link guarantees

- Pages are self-contained: CSS and JS are inline, with no remote
  subresources, so they work from a file system or an unzipped folder.
- All navigation links are relative and resolve to files in the same bundle
  (the HTML formatter ships exactly the pages the exporter wrote).
- Embedded data is serialized script-safe (`<`, `>`, `&` as `\uXXXX`), so team
  or club names such as `</script>` cannot break out of the page.
- Privacy classification and the manifest SHA-256 are carried per artifact;
  the destination re-checks the hash before writing (parity check).

## Atomic writes

The ZIP is built in a temporary file in the target directory and moved into
place only if every artifact passed the parity check. A failed artifact leaves
the previous bundle untouched and removes the temporary file.

## WordPress / iframe embedding

Upload the unzipped folder to any static location and embed the season page:

```html
<iframe src="https://example.org/sesong/sesjonplan.html"
        title="Sesongplan" style="width:100%;border:0" height="1400"></iframe>
```

Pages add the `rvv-embedded` class to `<html>` when framed, which hides the
navbar chrome; they never navigate the parent frame. Relative links inside the
iframe keep working because the folder is uploaded as a unit.

## Verification

`tests/test_offline_bundle_e2e.py` exports a frozen fixture, unzips it and
checks that every relative link resolves, that no remote URLs are present, that
the embedded hook exists and that a failed artifact cannot replace a bundle.

## Known limits

Wiring this to the canonical approved-season projection and a CLI command is
not part of this change; callers pass an already approved plan and its
revision/fingerprint. Publication readiness stays gated and opt-in elsewhere.
