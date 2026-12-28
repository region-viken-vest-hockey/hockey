#!/usr/bin/env bash
# Build, archive and smoke-test the unsigned Apple Silicon application.
# Shared by the software-release and macos-package workflows, and usable on a Mac.
# Needs macOS on arm64 and a Python with requirements.lock and PyInstaller installed.
#
# Usage: RELEASE_DIR=<dir> BUILD_ROOT=<dir> scripts/build-macos-app.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
release_dir="${RELEASE_DIR:?RELEASE_DIR is required}"
build_root="${BUILD_ROOT:?BUILD_ROOT is required}"
python="${PYTHON:-python}"
season="${SMOKE_SEASON:-2026-2027}"
export RVV_ARCHIVE_PLATFORM=macos-arm64 RVV_CHANNEL=macos-stable RVV_EXECUTABLE_NAME=rvv-miniputt

fail() {
  echo "::error::$*" >&2
  exit 1
}

[[ "$(uname -s)/$(uname -m)" == "Darwin/arm64" ]] || fail "the macOS application must be built on Apple Silicon"
mkdir -p "$release_dir" "$build_root"
smoke="$(mktemp -d "$build_root/smoke.XXXXXX")"

"$python" -m PyInstaller --noconfirm \
  --workpath "$build_root/work" --distpath "$build_root/dist" \
  packaging/macos/rvv-miniputt.spec
app="$build_root/dist/rvv-miniputt.app"
"$app/Contents/MacOS/rvv-miniputt" version --json > "$build_root/version-built.json"
"$python" scripts/software-release-metadata.py archive \
  --app-dir "$app" --version-json "$build_root/version-built.json" --out-dir "$release_dir"

# Everything below runs the extracted artifact, with no Python or Git on PATH.
# The release directory may still hold archives of earlier versions.
version="$(sed -n 's/.*"version": "\([^"]*\)".*/\1/p' "$build_root/version-built.json")"
artifact="$release_dir/rvv-miniputt-$version-macos-arm64.zip"
[[ -n "$version" && -f "$artifact" ]] || fail "the archive of the version just built is missing: $artifact"
ditto -x -k "$artifact" "$smoke/app"
extracted="$smoke/app/rvv-miniputt.app"
codesign --verify --deep --strict "$extracted" || fail "the bundle seal did not survive archiving"
mkdir -p "$smoke/data/season" "$smoke/home"
run_app() {
  env -i HOME="$smoke/home" PATH=/nonexistent RVV_MINIPUTT_DATA_DIR="$smoke/data" \
    "$extracted/Contents/MacOS/rvv-miniputt" "$@"
}
run_app --help > "$release_dir/smoke-help.txt"
run_app version --json > "$release_dir/smoke-version.json"
run_app capabilities --json > "$release_dir/smoke-capabilities.json"
run_app status > "$release_dir/smoke-status.txt"
cmp -s "$build_root/version-built.json" "$release_dir/smoke-version.json" \
  || fail "version report differs between build output and extracted artifact"

cp -R "season/$season" "$smoke/data/season/"
run_app season status --season "$season" | tee "$release_dir/smoke-season.txt"
diff -r "season/$season" "$smoke/data/season/$season" || fail "a read-only command changed the season"
echo "Smoke test passed: $(du -sh "$extracted" | cut -f1) unpacked, $(du -h "$artifact" | cut -f1) zipped"
