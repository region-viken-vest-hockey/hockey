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
| Application bundle | `rvv-miniputt.app` (universal2: arm64 + x86_64) | Standard macOS distribution format; supports both Apple Silicon and Intel Macs. |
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
    MacOS/rvv-miniputt                          <- universal2 executable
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

## Architecture: universal2 (arm64 + x86_64)

The application is built as a universal2 binary to run natively on both
Apple Silicon (arm64) and Intel (x86_64) Macs.

### Build process

1. Build twice with PyInstaller, once with `--target-arch=arm64` and once with
   `--target-arch=x86_64`, producing two separate `rvv-miniputt.app` bundles.
2. Use `lipo` to combine the two `rvv-miniputt` executables into a single
   universal2 binary.
3. Replace the executable in one of the bundles (convention: arm64) with the
   universal2 binary.
4. Code sign the universal2 bundle with hardened runtime.
5. Notarize with Apple.
6. Staple the notarization ticket.

### Build commands (from repository root in a build virtualenv)

```bash
# Common setup
python -m venv ~/rvv-build/venv
~/rvv-build/venv/bin/python -m pip install --require-hashes -r requirements.lock pyinstaller

# Build arm64
~/rvv-build/venv/bin/pyinstaller --noconfirm \
  --workpath ~/rvv-build/work-arm64 \
  --distpath ~/rvv-build/dist-arm64 \
  --target-arch=arm64 \
  packaging/macos/rvv-miniputt.spec

# Build x86_64 (on arm64 runner, use arch -x86_64 or a separate x86_64 runner)
arch -x86_64 ~/rvv-build/venv/bin/pyinstaller --noconfirm \
  --workpath ~/rvv-build/work-x86_64 \
  --distpath ~/rvv-build/dist-x86_64 \
  --target-arch=x86_64 \
  packaging/macos/rvv-miniputt.spec

# Combine into universal2
lipo -create \
  ~/rvv-build/dist-arm64/rvv-miniputt.app/Contents/MacOS/rvv-miniputt \
  ~/rvv-build/dist-x86_64/rvv-miniputt.app/Contents/MacOS/rvv-miniputt \
  -output ~/rvv-build/dist-universal/rvv-miniputt.app/Contents/MacOS/rvv-miniputt

# Copy the rest of the arm64 bundle (Resources, Frameworks, etc.) as the base
cp -R ~/rvv-build/dist-arm64/rvv-miniputt.app ~/rvv-build/dist-universal/
# Replace the executable with the universal2 one
cp ~/rvv-build/dist-universal/rvv-miniputt.app/Contents/MacOS/rvv-miniputt \
   ~/rvv-build/dist-universal/rvv-miniputt.app/Contents/MacOS/rvv-miniputt

# Code sign with hardened runtime
codesign --force --deep --sign "Developer ID Application: <Team Name> (TEAM_ID)" \
  --options runtime \
  --entitlements packaging/macos/entitlements.plist \
  ~/rvv-build/dist-universal/rvv-miniputt.app

# Notarize
xcrun notarytool submit ~/rvv-build/dist-universal/rvv-miniputt.app.zip \
  --apple-id "<apple-id>" --team-id "<team-id>" --password "<app-specific-password>" \
  --wait

# Staple
xcrun stapler staple ~/rvv-build/dist-universal/rvv-miniputt.app
```

## Code signing and notarization strategy

### Requirements

- Apple Developer Program membership ($99/year)
- Developer ID Application certificate
- App-specific password for notarization
- Xcode command line tools (`codesign`, `xcrun notarytool`, `xcrun stapler`)

### Entitlements

The app uses the hardened runtime with minimal entitlements:

```xml
<!-- packaging/macos/entitlements.plist -->
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>com.apple.security.cs.allow-jit</key>
    <true/>
    <key>com.apple.security.cs.allow-unsigned-executable-memory</key>
    <true/>
    <key>com.apple.security.cs.disable-library-validation</key>
    <true/>
    <key>com.apple.security.network.client</key>
    <true/>
</dict>
</plist>
```

- `allow-jit` and `allow-unsigned-executable-memory`: Required for Python's JIT and some C extensions.
- `disable-library-validation`: Required for Python to load bundled C extensions.
- `network.client`: Required for calendar scraping and update checks.

### Gatekeeper compliance

With the hardened runtime, Developer ID signing, and notarization, the app
passes Gatekeeper on macOS 10.15+. Users can launch it by double-clicking or
from Terminal without "Right-click → Open" workarounds.

### CI integration

The GitHub Actions workflow `.github/workflows/software-release.yml` is
extended with a macOS build job that runs on `macos-latest` (Apple Silicon)
and `macos-13` (Intel, via `macos-13` runner for x86_64). The workflow:

1. Builds arm64 on `macos-latest`
2. Builds x86_64 on `macos-13`
3. Downloads both artifacts and combines with `lipo` on `macos-latest`
4. Code signs and notarizes (requires secrets: `APPLE_DEVELOPER_ID_CERTIFICATE`, `APPLE_DEVELOPER_ID_PASSWORD`, `APPLE_TEAM_ID`, `APPLE_ID`)
5. Uploads the signed/notarized universal2 app as a release artifact

## Install, launch and uninstall (operator)

- Install: Download `rvv-miniputt-<version>-macos-universal2.zip`, unzip, drag
  `rvv-miniputt.app` to `/Applications` (or `~/Applications`).
- Launch: Double-click `rvv-miniputt.app` or run
  `/Applications/rvv-miniputt.app/Contents/MacOS/rvv-miniputt status` from Terminal.
  Operator data is read and written under `~/Library/Application Support/RVV Miniputt/data`.
- Uninstall: Delete `/Applications/rvv-miniputt.app`. This removes only
  application files. Operator data stays. Delete `~/Library/Application Support/RVV Miniputt/`
  only after the operator has copied any exports they want to keep.

## Update implications

The macOS distribution uses the same update mechanism as Windows (see
`tournament_scheduler/distribution_update/` and `docs/windows-distribution.md`):
a signed manifest with version floors, downloaded and verified by the client.
The channel for macOS is `macos-stable`.

## Software release procedure

Extended from the Windows procedure in `.github/workflows/software-release.yml`.
The workflow now has a `macos-build` job that runs in parallel with the Windows
build, and a combined `sign-notarize-macos` job that handles the universal2
creation, code signing, and notarization.

### One-time repository setup (maintainer)

In addition to the Windows setup:

- Environment `software-release` (same as Windows) also guards macOS signing.
- Secrets needed for macOS:
  - `APPLE_DEVELOPER_ID_CERTIFICATE`: Base64-encoded Developer ID Application certificate (.p12)
  - `APPLE_DEVELOPER_ID_PASSWORD`: Password for the .p12 certificate
  - `APPLE_TEAM_ID`: Apple Developer Team ID
  - `APPLE_ID`: Apple ID email for notarization
  - `APPLE_APP_SPECIFIC_PASSWORD`: App-specific password for notarization

Bootstrap (macOS):

1. Export the Developer ID Application certificate as `.p12` from Keychain Access.
2. Base64-encode it: `base64 -i Cert.p12 -o Cert.p12.b64`
3. Add `APPLE_DEVELOPER_ID_CERTIFICATE` (content of `.b64`), `APPLE_DEVELOPER_ID_PASSWORD`, `APPLE_TEAM_ID`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` to the `software-release` environment secrets.
4. Create `packaging/macos/entitlements.plist` (see above) and commit.
5. Dispatch `mode=build-only` to test the full macOS pipeline.

## Verification status

| Check | Status |
|---|---|
| PyInstaller analysis and bundling of the spec | Verified on Linux (not macOS). All 30 HTML templates are bundled. |
| arm64 build on macos-latest | Not yet run. |
| x86_64 build on macos-13 | Not yet run. |
| lipo universal2 combination | Not yet run. |
| Code signing with hardened runtime | Not yet run. |
| Notarization with notarytool | Not yet run. |
| Stapling | Not yet run. |
| Gatekeeper acceptance on clean macOS | Not yet run. |
| Frozen binary: `--help`, `status`, separation guard | Not yet run. |
| Norwegian filenames, Excel/CSV/iCal exports opening on macOS | Not yet run. |
| Representative read-only RVV commands against copied canonical data on macOS | Not yet run. |