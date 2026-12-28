# macOS distribution layout

This document describes the self-contained macOS packaging of `rvv-miniputt`
(issue #984). The packaged CLI runs the same
`tournament_scheduler.cli.rvv_cli.main` as the `rvv-miniputt` console script and
`scripts/rvv-miniputt`. Packaging adds no scheduling, verification or
publication logic.

## Chosen layout

| Concern | Choice | Why |
|---|---|---|
| Bundler | PyInstaller, **onedir** mode, spec at `packaging/macos/rvv-miniputt.spec` | Targets the existing entry point. Onedir starts faster than onefile and keeps the app folder replaceable as a whole. |
| Entry point | `packaging/macos/rvv_miniputt_launcher.py` | Thin wrapper: places mutable data, then calls `main()`. |
| Application bundle | `rvv-miniputt.app` (arm64) | Standard macOS format. Intel is added only if an operator needs it. |
| Install (application) | Drag to `/Applications` or `~/Applications` | Standard macOS install; no installer needed. |
| Mutable data | `~/Library/Application Support/RVV Miniputt/data/` (override: `RVV_MINIPUTT_DATA_DIR`) | Standard macOS data location, outside the app bundle. |
| Version metadata | `tournament_scheduler/distribution.py::version_metadata()` | Deterministic: name, version and `distribution` (`packaged` or `source`). No timestamps, host or git state. |

The launcher does three things before handing over to the CLI:

1. It refuses to continue if the data root is inside the application directory.
2. It creates the data root and changes into it. The application resolves
   `season/`, `export/` and `.pipeline/` relative to the current directory, so
   all mutable state lands in the data root without changes to application code.
3. It sets `RVV_CANONICAL_SEASON_ROOT` to `<data root>/season` unless the
   operator has already set it.

It also reconfigures stdout and stderr to UTF-8 so Norwegian characters and
status glyphs display correctly.

Resulting tree (after drag-install to `/Applications`):

```text
/Applications/rvv-miniputt.app/                 <- replaceable on update
  Contents/
    MacOS/rvv-miniputt                          <- arm64 executable
    Resources/...                               <- bundled Python, libs, data
~/Library/Application Support/RVV Miniputt/data/  <- operator data; kept on uninstall
  season/  export/  .pipeline/
```

## Playwright and Chromium

- The Python `playwright` package is bundled. The calendar scraper imports it
  at module load, so excluding it would break the CLI.
- Chromium browser binaries are **not** bundled. Browser recovery is an
  optional, advanced step. It needs network access and writes per user to
  `~/Library/Caches/ms-playwright`, with no administrator rights.

## Build

`scripts/build-macos-app.sh` builds, archives and smoke-tests the application. It
runs on an Apple Silicon Mac, from the repository root:

```bash
python3.12 -m venv ~/rvv-build/venv
~/rvv-build/venv/bin/python -m pip install --require-hashes -r requirements.lock
~/rvv-build/venv/bin/python -m pip install pyinstaller==6.11.1
PYTHON=~/rvv-build/venv/bin/python RELEASE_DIR=~/rvv-build/release BUILD_ROOT=~/rvv-build \
  scripts/build-macos-app.sh
```

The architecture is set by `target_arch` in the spec. PyInstaller rejects
`--target-arch` on the command line when a spec file is given.

The smoke test extracts the archive and runs the application with no Python or
Git on `PATH`. It checks the bundle seal, `--help`, `version`, `capabilities`
and `status`, then reads a copy of a season and confirms that it is unchanged.

Two workflows use the script: `macos-package.yml` on pull requests that change
the packaging, and `software-release.yml` on manual dispatch. Both keep the
result as a workflow artifact. Neither publishes a macOS build.

## Install, launch and uninstall

- Install: download the `rvv-miniputt-macos-arm64-unsigned` artifact, unzip it and
  the archive inside, and move `rvv-miniputt.app` to `~/Applications`.
- Launch: the application is command-line only, so double-clicking shows nothing.
  Run it from Terminal:
  `~/Applications/rvv-miniputt.app/Contents/MacOS/rvv-miniputt status`.
- First launch: the application is not notarized, so macOS blocks a downloaded
  copy. Approve it under System Settings > Privacy & Security. A copy built on the
  same Mac is not quarantined.
- Uninstall: delete `rvv-miniputt.app`. Operator data stays. Delete
  `~/Library/Application Support/RVV Miniputt/` only after copying any exports
  that should be kept.

## Manual checklist on a clean Mac

1. Use a Mac or user account without Python, Git or this repository.
2. Install and approve the application as described above.
3. Run `version --json` and check that `distribution` is `packaged`.
4. Copy a season to `~/Library/Application Support/RVV Miniputt/data/season/` and
   run `season status --season <season>`.
5. Export the season and open the Excel, CSV and calendar files, including files
   with Norwegian characters in their names.
6. Delete the application and check that the data folder is still there.

## Signing and notarization (not set up)

PyInstaller signs the bundle ad hoc, which Apple Silicon requires before it runs
any code. That does not satisfy Gatekeeper on another Mac. Distribution to other
people needs:

- an Apple Developer Program membership and a Developer ID Application certificate;
- `codesign` with the hardened runtime and `packaging/macos/entitlements.plist`,
  applied to the extracted application, not to the archive;
- `xcrun notarytool submit --wait`, then `xcrun stapler staple`;
- the archive, manifest and checksums regenerated **after** stapling, because
  signing changes the bytes, and the manifest signed like the Windows one.

The certificate and Apple credentials belong in the `software-release` environment.

## Updates

The updater does not handle macOS yet. It extracts the Windows folder layout, and
no signed `macos-stable` manifest is published. Replace the application by hand.
