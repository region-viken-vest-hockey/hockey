# Read-only MCP transport

Claude Desktop is the intended packaged host; Claude Code remains a developer
adapter. This directory supplies a bounded stdio MCP transport, not a proven
fresh-machine installer or self-contained Claude Code plugin.

## Boundary

`src/server.py` implements newline-delimited JSON-RPC initialize, ping,
`tools/list` and `tools/call`. It delegates only to the existing closed
`local_api.tools.ToolRegistry`: `season_summary`, `tournament_inspection`,
`ice_time_sources`, `move_preview`, `constraints`, `booking_status`,
`move_candidates`, `replacement_candidates`, `shortage_candidates`,
`change_preview`, `request_preview`, `change_history`. Inputs have exact, extra-forbidden schemas;
move intent validation and domain previews remain canonical application behavior.
Errors retain machine codes and bounded text, without exception details/paths.
No shell, arbitrary filesystem, network fetch, mutation, approval, publication
or apply operation is exposed. A caller-supplied confirmation/digest cannot
make apply reachable. No human-apply channel is implemented.

Both `RVV_MINIPUTT_WORKSPACE` (absolute directory containing `season/<season>/`
and `ice_time/`) and
`RVV_MINIPUTT_SEASON` are required. The manifest wires these from required
`user_config.workspace` and `user_config.season`; there is no current-directory,
repository, install-directory or default-season fallback. All calls are scoped
to that configured season. These directories must exist and resolve strictly
inside the selected workspace. Before registry construction and at the start of
every tool call the adapter walks both trees with `lstat`, refusing any symlink
at any depth, including the season lock, canonical/partition files and ice-time
JSON files. Refusals use the stable `workspace_containment` code; no domain
service is constructed when the initial tree check fails. Restart after fixing
an initial containment refusal. Mutable data stays in the selected workspace.

**Trusted workspace required:** the workspace must be a private directory owned
by the user and not writable by other users or untrusted processes. The adapter
rejects symlinks but does not defend against concurrent modification by a hostile
local writer. There is a residual check/use (TOCTOU) window: canonical services
open paths normally, not descriptor-relative. Do not use a shared/untrusted
writable workspace; these checks are not a filesystem sandbox.

## Generate disposable bundle input

From a checkout with the canonical application dependencies installed:

```sh
venv/bin/python rvv-miniputt-mcpb/build_bundle.py /absolute/new/temp/rvv-mcpb
```

The destination must not exist and must be outside the checkout. The generator
copies the static transitive application import closure from the root
`tournament_scheduler/`, immutable club profiles, transport, manifest and icons.
It derives dependency declarations from the root `pyproject.toml`; it does not
resolve dependencies, rewrite a lock, package tests/caches, or modify sources.
For optional MCPB tooling, run `mcpb validate` / `mcpb pack` on this **generated**
directory, never directly on this source directory.

The tracked `src/tournament_scheduler/` copy is unused legacy scaffolding,
superseded by the generated bundle; it is not refreshed by this build path.
Source-tree server launch explicitly excludes that copy and requires the
installed canonical application. Generated launch imports its staged canonical
application snapshot instead.

## Verification and limits

```sh
venv/bin/python -m pytest tests/test_mcpb_protocol.py
```

These tests are in the normal quick gate. They launch the generated transport
from a foreign directory with isolated Python import paths (no repository root,
editable-install hooks or user site), using already-installed dependencies and
synthetic promoted-season workspaces. They check actual protocol responses,
exact tool schemas, inspect/preview success, stale/malformed requests, workspace
isolation, unchanged canonical/history bytes and unreachable apply. In-process
outbound socket connections are denied in the test subprocess.

This proves only a hermetic staged-bundle protocol surface on the test machine.
macOS/Windows are intentionally not declared in the manifest until verified;
Claude Desktop remains the intended host and that verification is out of scope here.
It does **not** prove a fresh-machine one-file install, offline uv resolution,
macOS/Windows acceptance, bundle size/startup measurements, signing/notarization,
MCP Apps UI or trusted human confirmation/apply. The `uv` manifest remains a
runtime-dependent development/package scaffold, not a bundled Python runtime.
Those acceptance requirements remain outside this transport slice.
