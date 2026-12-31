# CI: required checks and branch protection

This documents the checks introduced for issue #16 — automatic, visible
evidence of test/reproducibility health on every PR and push to
`main`, since an autonomous operator needs independently enforced evidence
before changes are trusted or merged, not just a local "hundreds of tests
passed" claim in a commit message.

## Required-fast tier

`.github/workflows/ci.yml` runs the full fast tier when its code, test or
workflow path filters match. Season data, exports, inputs, documentation and
agent instructions match none of them, so a change limited to those runs no code
tests, lint, type checks or `make check`, from any agent, hook, workflow or
PR. Non-code means `season/`, `export/`, `changes_and_confirmations/`,
`existing_schedule/`, `inputs/`, `input.xlsx`, `docs/`, `.agents/`, `.claude/`,
`.chatgpt/`, `.codex/`, `.opencode/`, `.pi/` and `*.md`. Season audit and
publication gates still apply. A change that also touches code is a code change. The small
`.github/workflows/tracked-path-portability.yml` companion runs on every pull
request and every push to `main`, including data-only changes. Every job in
this tier makes **no live external calendar/network call** — all fixtures are
synthetic or in-memory, so the tier is safe to require as a merge gate without
flaking on a real club's calendar site being slow or down.

The canonical local verification entrypoint is `scripts/check` (or `make
check`, which delegates to it). With no arguments it runs the default
quick/PR tier. CI invokes phase selectors such as `scripts/check quick` and
`scripts/check cli-smoke` so GitHub can keep separate visible status checks
without duplicating the underlying command sequence in workflow YAML. See
[quick vs full](#quick-vs-full-when-to-use-which) below for the slower lanes.

The repository launcher `scripts/rvv-miniputt` selects `venv/bin/python3` first,
then an explicit `PYTHON`, then the interpreter under `actions/setup-python`'s
`pythonLocation` when present, and otherwise `python3` on PATH. CI deliberately
skips mise tool installation: its shims may precede setup-python on PATH, but
must not replace the interpreter where the locked dependencies were installed.

| Job (status check name)                          | What it covers |
|----------------------------------------------------|----------------|
| `Tracked path portability`                          | The always-on companion workflow runs `scripts/check tracked-paths` to inspect the complete Git index and reject paths that collide after NFC normalization and case folding, independently of the runner filesystem. |
| `Python dependency lock freshness`                  | `scripts/check dependency-lock` — recreates `requirements.lock` from `pyproject.toml` with pip-tools and fails if the committed hash-checked lock would change. |
| `Python quick test suite`                           | `scripts/check quick` — the default `pytest` run (excludes `slow`, `integration`, `harness` and `live`-marked tests), covering the fast unit/component suite except the files the `operator`, `reproducibility` and `portability` phases run themselves (listed as arrays in `scripts/check`). |
| `Operator manifest & escalation tests`              | `scripts/check operator` — `test_run_manifest.py`, `test_capability_result.py`, `test_escalation.py`, `test_operator_run.py` specifically, as their own visible check. |
| `Deterministic planner reproducibility`             | `scripts/check reproducibility` — `test_reproducibility.py`, where the same config/seeds must reproduce the same selected-candidate metadata and plan dates across two independent runs. |
| `CLI integration smoke test`                        | `scripts/check cli-smoke` then `scripts/check cli-contracts` — the real-subprocess CLI smoke test plus the public CLI contract suite (every maintained top-level command: usage/exit-code/stdout-stderr and machine-parseable `--json` output). |
| `Git-free portability acceptance`                   | `scripts/check portability` — `tests/test_portability_acceptance.py` and `tests/test_portability_real_flow.py` (production Stage 3 planner, promotion, approve/dry-run edit, restart, stale revision, crash-after-install, path traversal, cross-process writer lease), `tests/test_portability_two_stores.py` (one season in a local store and in a copied season root: equal edits, booking status, production export and offline bundle, and a writer killed during a commit), `tests/test_export_orchestrator_boundary.py` (public delivery refused without approval, verification or parity), `tests/test_manual_ice_time_source.py` (a season planned only from ice times entered by hand), `tests/test_region_clubs.py` (a season planned, checked and exported with the clubs of another region) and `tests/test_season_directory.py` (another region goes from a team file to a promoted season with commands only): local-bundle import, canonical create/inspect/CAS edit, restart stability, exporter determinism, migration fail-closed and adversarial cases. In-process outbound network calls via the patched Python socket operations are denied for the acceptance tests; this is in-process Python socket denial, not comprehensive network isolation. Subprocess isolation is credential- and PATH-based (no Git, no GitHub tokens, no repository-root input) rather than a separate network namespace. |
| `Secret scanning (gitleaks)`                        | `gitleaks/gitleaks-action`, configured via the existing `.gitleaks.toml`. |

Python jobs install from the committed hash-checked `requirements.lock` with `pip install --require-hashes -r requirements.lock` and then install the repository with `pip install --no-deps -e .`; they do not resolve the broad dependency ranges in `pyproject.toml` during normal CI. Dependencies are cached via `actions/setup-python`'s built-in `cache: pip`, keyed on `requirements.lock` and `pyproject.toml`, across jobs that install the locked set.

`pyproject.toml` remains the canonical direct dependency declaration. Refresh the lock intentionally with `scripts/refresh-python-lock.sh` (or `make dependency-lock` to verify freshness after refresh). The refresh script uses pip-tools and generates the lock with all optional dependency groups, so test dependencies are pinned alongside runtime dependencies. Platform/browser assets that are not Python packages, such as Playwright Chromium binaries, remain managed by their existing installers.

## Dependency vulnerability audit (advisory)

`make dependency-audit` (or `python3 scripts/dependency-audit.py`) runs PyPA
[`pip-audit`](https://github.com/pypa/pip-audit) against `requirements.lock`
exactly as pinned (`--require-hashes`, no resolution or install), so runtime and
every optional extra are covered with their transitive pins. Install it with
`pip install pip-audit`; it needs network access to the PyPI advisory feed.
It is **not** part of `make check` or any PR check; the scheduled/manual
`Dependency vulnerability audit` workflow runs it weekly. It never touches
season state, publication or the lock.

| Exit | Meaning |
|---|---|
| 0 | Scan completed, no unwaived findings. |
| 1 | Scan completed with unwaived findings. Each line shows package, pinned version, advisory (plus aliases) and fixed version. |
| 2 | **Unknown**: pip-audit missing, feed/network failure, unparseable output or skipped dependencies. Never treat as green. |
| 3 | Waiver file invalid (fail closed). |

Remediation is a separate, reviewed change: bump the pin with
`scripts/refresh-python-lock.sh`, never inside a security-setup change. A finding
that cannot be fixed yet gets a waiver in `docs/dependency-audit-waivers.json`:
`{"package", "advisory" (id or alias), "reason", "expires" (ISO date, at most 180
days out)}`. Waivers are scoped to one package and advisory, lapse automatically
on expiry and are reviewed in the PR that adds them. Output is limited to the
fields above, and URL credentials in pip-audit errors are redacted. Findings in
the initial baseline are evaluated before any gating; the lane stays advisory.

Failure artifacts: the quick-suite job uploads its `htmlcov/` coverage
report; the reproducibility and CLI-smoke jobs upload their `--basetemp`
directory (generated run manifests, checkpoints, logs) on failure so a
human or agent can inspect exactly what state a failing run produced.

## Browser-based operator workflows

The repository also contains manual, browser-dispatched workflows for trained
volunteers. They are not PR checks; they are operational entrypoints under the
GitHub **Actions** tab and remain thin wrappers over `scripts/rvv-miniputt`.

| Workflow file | Browser name | Main use | Mutation boundary |
|---|---|---|---|
| `.github/workflows/season-validate.yml` | `Sesong: valider inndata` | Validate a supplied workbook path, run the canonical quick check/operator validation path, and upload `input-fingerprint.json`, status, logs, manifest, and validation/export artifacts. | `contents: read`; no publish flags. |
| `.github/workflows/season-review-bundle.yml` | `Sesong: lag vurderingspakke` | Generate the review bundle from a workbook, create a publish dry-run/privacy report, upload review HTML/exports/logs/manifest, and optionally create/comment on a GitHub issue. | `contents: read`, `issues: write`; no `--confirm-public`. |
| `.github/workflows/season-publish.yml` | `Sesong: publiser godkjent pakke` | Download the approved review artifact, rerun publish dry-run, verify the exact approved `bundle_fingerprint`, then publish only if the changes still match the approved `change_code` from the review bundle's `publish-preview.json`, and call `operator publish --confirm-public`. | `contents: write`, `actions: read`, protected `pages-publication` environment, `PUBLISER` confirmation. |
| `.github/workflows/season-rollback.yml` | `Sesong: rull tilbake publisering` | Roll `/latest/` back to a selected published `run_id` through `operator rollback --confirm-public`. | `contents: write`, protected `pages-publication` environment, `RULL_TILBAKE` confirmation. |

Repository maintainers should configure the `pages-publication` environment
with required reviewers for the publisher/approver role. Generation and
publication intentionally live in different workflows and permissions: a
review-bundle run can never publish as a hidden side effect, and publish cannot
run unless the operator supplies the review artifact id, exact run id, and exact
bundle fingerprint from the reviewed preview.

Regression coverage lives in
`tests/test_github_actions_operator_workflows.py`. It statically parses these
workflow files and verifies manual dispatch, permission boundaries, canonical
CLI delegation, required artifacts, protected publish/rollback environments,
and the absence of direct `gh-pages`/pipeline-module publishing logic.

## Slower/optional tier: full lane, live and harness

Unchanged by this issue, and intentionally *not* required on every PR:

- **`.github/workflows/software-release.yml`** — manual dispatch only (nothing
  runs on push, tag or schedule); builds, smoke-tests and signs the
  **Windows x64** PyInstaller candidate and can publish it as a software Release
  (`publish` mode). It also builds an unsigned **macOS arm64** candidate, which
  stays a workflow artifact and is never published. There is no Linux build yet.
- **`.github/workflows/macos-package.yml`** — builds and smoke-tests the unsigned
  macOS arm64 application on pull requests that change its packaging. It has no
  secrets and publishes nothing.

### `scripts/check full` — the comprehensive hermetic lane

The quick tier intentionally skips `slow` and `integration` tests. To prove
those tests still work together (and to exercise the real canonical
`input.xlsx` planner path that would otherwise stay dark between releases),
run the full lane:

```bash
scripts/check full        # lint + full-tests + rules-report
scripts/check full-tests  # just: quick + slow + hermetic integration (one pytest run)
scripts/check slow        # just the hermetic slow tests (canonical workbook/planner)
scripts/check integration # just the hermetic/local subprocess + multi-stage tests
```

`scripts/check full` prints a per-phase timing summary and runs pytest with
`--durations=25`, so a deterministic-phase performance regression stays
attributable. The pipeline itself records coarse phase timings in the run
manifest (`timing`), keeping solver/search budgets
(`stage3_local_search_seconds`, `stage3_cp_sat_seconds`) separate from the
deterministic overhead (`stage3_verification_seconds`,
`stage3_decision_context_seconds`, ...).

The full lane is run by `.github/workflows/full-verification.yml` on a nightly
`schedule:` and on `workflow_dispatch:` — it is deliberately **not** a required
PR status check, because it includes the multi-minute canonical-planner tests.
Its failure is still a normal, visible, actionable workflow run with uploaded
artifacts. The hermetic job provisions Playwright Chromium before invoking its
canonical check command so browser-backed repository tests can run without
CI-only exclusions. The workflow does not scrape live external sources.

### Test markers and lane separation

`pyproject.toml` registers four markers, and the default `addopts` selection
excludes all of them (quick = fast hermetic unit/component tests only):

| Marker | Meaning | Lane |
|---|---|---|
| `slow` | Deterministic but long-running (real canonical workbook/planner). | Included in `scripts/check full`; excluded from quick. |
| `integration` | Hermetic/local subprocess or multi-stage test (no network). | Included in `scripts/check full`; excluded from quick. |
| `harness` | Requires a specific external agent/tool runtime. | Only `scripts/check harness`; never quick or full. |
| `live` | Depends on a live external source/network service. | Only `scripts/check live` with `RVV_LIVE_TESTS=1`; never quick or full. |

This keeps `-m integration` predictable: it means "hermetic integration test
suitable for CI", not a mixture that also silently includes an unavailable
harness or a flaky upstream service. `harness`/`live` tests do not disappear
under a generic marker — they have their own selectable lanes. Live checks are
run only through an explicit local/manual `scripts/check live` invocation, not
by CI, so CI does not scrape calendars or depend on external markup/network
availability.

BookUp (Tønsberg) is a public deterministic source: there is no
authentication/MFA/manual-login test category. Its browser/DOM parser behavior
is covered hermetically without credentials in
`tests/test_scraper_bookup_deterministic.py`; the live reachability check in
`tests/test_live_sources.py` is classified as an external `live` test because it
depends on the public upstream service.

### Quick vs full: when to use which

- **Normal change / PR:** `make check` (quick tier). Fast; this is the default
  agent and CI feedback loop.
- **Before review/publication or on the nightly schedule:** `scripts/check full`,
  so slow planner and integration coverage cannot rot unnoticed.
- **When touching a calendar source or its parser:** the hermetic tests always
  run; additionally run `scripts/check live` if you need to confirm the real
  upstream service is still reachable.

## Which tests to run while working

| Step | Command | Use |
|---|---|---|
| Focused | `make test ARGS='-n0 tests/test_x.py'` | While iterating: the tests of the code being changed. `-n0` skips worker start-up, which pays off for a few files. |
| Component | `make test ARGS='tests/test_x.py tests/test_y_*.py'` | Before handoff: also the tests of every caller of the changed owner (`grep -rl <module> tests`). |
| Before handoff | `scripts/check lint quick` | Every code change. Add `operator`, `reproducibility`, `portability`, `cli-smoke` or `cli-contracts` when the change touches what they cover; `quick` does not run their files. |
| PR | `make check` and CI | All PR phases. |
| Full | `scripts/check full` | See below. |

Run `scripts/check quick operator reproducibility portability` instead of a
focused selection when the impact is uncertain or the change touches canonical
state, locks, verification, publication, security, persistence, `conftest.py`
or shared test support. Targeted runs never replace CI.

A code change to one of the files `quick` leaves out is verified by naming its
phase. `pytest` run directly still selects every fast test.

## Timing

`scripts/check` prints the wall time of each phase, and on CI also writes it to
the job summary. `quick` lists its 25 slowest tests and `portability` its 10.
Installation and queue time are separate GitHub steps and are not in these
numbers. To compare two commits, run on the same idle machine with the locked
dependencies:

```bash
scripts/check quick                      # wall time and slowest tests
venv/bin/python3 -m pytest --no-cov -q --durations=100 -m "not live and not harness"  # full
```

## Recommended branch protection

On the `main` branch, enable **Require status checks to pass before
merging** and require these exact check names (they're the job `name:`
values above, as GitHub renders them):

- `Python dependency lock freshness`
- `Python quick test suite`
- `Operator manifest & escalation tests`
- `Deterministic planner reproducibility`
- `CLI integration smoke test`
- `Secret scanning (gitleaks)`

Also recommended: **Require branches to be up to date before merging**, so
a stale PR can't merge past a check that has since caught a regression on
`main`. The slower/optional workflows above should **not** be added as
required checks — they're not triggered on every PR and would permanently
block merging. The same holds for the path-filtered jobs in `ci.yml`: a
required job that never starts leaves a non-code PR pending. Require one
summary check that always runs, not the filtered jobs themselves.

## Local pre-push gate and sandboxed harnesses

A global pre-push hook, where installed, runs `scripts/check lint` on every push, which takes about a minute. It does not run the full PR gate. It should skip a push that changes only non-code paths. The full quick PR tier, `make check` (dependency lock, lint, file length, tracked-path portability, quick tests, rules report, CLI contracts, secret scan), belongs to PR creation and CI, not to each push. The rules report is the expensive phase, about two and a half minutes. Run `make check` locally before opening a PR that changes code, and never for a non-code change. Run `git push` in the foreground, because the lint gate still runs in the push. Never background it.

- **Network:** the `dependency-lock` phase needs `pypi.org` and `files.pythonhosted.org`. Pushes and PR creation need `github.com`. Declare these hosts in the harness's network allowlist for the push command. Do not work around the hook.
- **Caches:** the hook defaults `PIP_TOOLS_CACHE_DIR`, `PIP_CACHE_DIR` and `MISE_CACHE_DIR` to a writable scratch directory when they are unset. A sandbox that mounts the home cache read-only needs nothing more. Set them yourself only to choose a different location.
- **Verify the lock first:** `scripts/check dependency-lock` must exit 0 and leave `requirements.lock` unchanged before the push.
- **Interpreter in fresh worktrees:** a new agent worktree has no `./venv`. `scripts/check` then uses `python3.12` (pinned in `mise.toml`) and refuses to run the lock check under a different minor version than the one recorded in `requirements.lock`, instead of regenerating the lock with an unpinned system `python3`. Run `make install` (or `make bootstrap`) in the worktree to provision the pinned Python and `./venv`. If `venv` creation fails with a missing `ensurepip`, use the mise/bootstrap Python rather than installing an OS `python3.x-venv` package. Orca's per-repo setup hook runs `make sync` for every new worktree; if a worktree still has no `./venv`, the gate now stops immediately with a `make sync` hint instead of failing deep inside a phase with `No module named ruff`.
- **Config writes:** in a sandboxed shell, `.git/config.lock` can be mounted and cannot be removed, so any command that writes `.git/config` fails with "could not lock config file". Use `git switch --no-track -c <branch>` and `gh pr create --head <branch>`, which need no upstream. Do not set upstream tracking from inside the sandbox.
- **Partial success:** if `git push` exits non-zero after the remote branch exists, confirm with `git ls-remote --heads origin <branch>` against `git rev-parse HEAD` before retrying or repeating the push.
- **Stale locks:** remove `.git/config.lock` only after confirming that no git process holds it. Ask the owner first if the lock is not clearly stale.
- **Hook location:** the pre-push hook is user-global, at `~/.config/git/hooks/pre-push` (`core.hooksPath`). It is not versioned in this repository, so changes to it stay on that machine. Its directory can be read-only from the Bash sandbox; edit the file with the file-edit tools, not shell redirection.
- **Bypass:** `SKIP_LOCAL_CHECK=1` skips the local gate. Use it only when the repository owner has decided the gate does not apply.
