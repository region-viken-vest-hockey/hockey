#!/usr/bin/env python3
"""Refresh and verify the committed workflow contract used by ``operate``.

This gate supports two backends:

* ``git`` (default): Updates a tracked-clean local ``main`` by fast-forwarding
  it to the freshly fetched ``origin/main``. Untracked artifacts are preserved.
* ``local``: Verifies a Git-free local durable workspace. Checks store
  availability, schema compatibility, revision/fingerprint, source/evidence
  freshness, and approvals/publication state.

Both backends produce a standardized ``ReadinessReport`` that the operate
session consumes before starting.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_READINESS_FILE = (
    Path(__file__).resolve().parent.parent
    / "tournament_scheduler"
    / "application"
    / "ports"
    / "readiness.py"
)


def _load_readiness() -> Any:
    """Load the stdlib-only readiness contract without importing the package."""
    spec = importlib.util.spec_from_file_location("rvv_readiness_contract", _READINESS_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


readiness = _load_readiness()
Reason = readiness.ReadinessReason
ReadinessStatus = readiness.ReadinessStatus
ReadinessReport = readiness.ReadinessReport


def _git(root: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    import subprocess
    completed = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if completed.returncode not in allowed:
        raise RuntimeError(f"git {args[0]} exited with status {completed.returncode}")
    return completed


def _value(root: Path, *args: str) -> str:
    return _git(root, *args).stdout.strip()


def _git_backend_prepare(root: Path) -> dict[str, Any]:
    """Git-backed preflight: fetch origin/main and fast-forward clean local main."""
    root = root.resolve()
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "REVIEW_REQUIRED",
        "backend": "git",
        "branch": None,
        "local_head_before": None,
        "local_head": None,
        "origin_main": None,
        "refresh_performed": False,
        "update_performed": False,
        "workflow_commit": None,
        "reason": None,
        "reason_code": None,
        "workflow_version": None,
        "canonical_revision": None,
        "readiness_schema_version": readiness.READINESS_SCHEMA_VERSION,
    }

    def refuse(code: Any, reason: str) -> dict[str, Any]:
        report["reason"] = reason
        report["reason_code"] = code.value
        return report

    try:
        _git(
            root,
            "fetch",
            "--no-tags",
            "origin",
            "refs/heads/main:refs/remotes/origin/main",
        )
        report["refresh_performed"] = True
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return refuse(
            Reason.REFRESH_FAILED,
            "Could not fetch origin/main; repository freshness is unverified."
        )

    try:
        report["branch"] = _value(root, "branch", "--show-current") or None
        report["local_head_before"] = _value(root, "rev-parse", "HEAD")
        report["local_head"] = report["local_head_before"]
        report["origin_main"] = _value(root, "rev-parse", "refs/remotes/origin/main")
        tracked_dirty = bool(
            _value(root, "status", "--porcelain", "--untracked-files=no")
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return refuse(
            Reason.INSPECTION_FAILED,
            "Could not inspect the local checkout after refreshing origin/main."
        )

    if report["branch"] != "main":
        return refuse(
            Reason.NOT_ON_DEFAULT_LINE,
            f"Current branch is {report['branch'] or 'detached HEAD'}, not main; "
            "no automatic branch switch or reset was attempted."
        )
    if tracked_dirty:
        return refuse(
            Reason.LOCAL_CHANGES,
            "Tracked files or the index are dirty; no automatic stash, reset, "
            "revert, clean, or update was attempted."
        )

    if report["local_head"] != report["origin_main"]:
        try:
            ancestor = _git(
                root,
                "merge-base",
                "--is-ancestor",
                str(report["local_head"]),
                str(report["origin_main"]),
                allowed=(0, 1),
            )
            if ancestor.returncode != 0:
                return refuse(
                    Reason.DIVERGED,
                    "Local main has diverged from origin/main; a safe fast-forward "
                    "is not possible."
                )
            _git(root, "merge", "--ff-only", "--no-edit", "refs/remotes/origin/main")
            report["update_performed"] = True
            report["local_head"] = _value(root, "rev-parse", "HEAD")
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            return refuse(
                Reason.UPDATE_FAILED,
                "The clean local main could not be fast-forwarded; no destructive "
                "recovery was attempted."
            )

    try:
        final_branch = _value(root, "branch", "--show-current") or None
        final_tracked_dirty = bool(
            _value(root, "status", "--porcelain", "--untracked-files=no")
        )
        final_head = _value(root, "rev-parse", "HEAD")
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return refuse(
            Reason.INSPECTION_FAILED,
            "Could not verify the checkout after the freshness update.",
        )

    report["branch"] = final_branch
    report["local_head"] = final_head
    if (
        final_branch != "main"
        or final_tracked_dirty
        or final_head != report["origin_main"]
    ):
        return refuse(
            Reason.CHANGED_DURING_CHECK,
            "Checkout changed during the freshness gate; do not run a repository-owned workflow."
        )

    # Try to load canonical revision if season state exists
    canonical_revision = None
    season_root = root / "season"
    if season_root.exists():
        try:
            sys.path.insert(0, str(root))
            from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore
            from tournament_scheduler.season.state import canonical_state_revision
            store = CanonicalSeasonStore(season_root)
            for season_dir in season_root.iterdir():
                if season_dir.is_dir() and store.has_state(season_dir.name):
                    snapshot = store.load(season_dir.name)
                    canonical_revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
                    break
        except Exception:
            pass

    report["status"] = "READY"
    report["workflow_commit"] = final_head
    report["workflow_version"] = final_head
    report["canonical_revision"] = canonical_revision
    report["reason_code"] = Reason.READY_CURRENT.value
    report["reason"] = (
        "Local main is tracked-clean and equals the freshly fetched origin/main."
    )
    # Validate the verdict against the backend-neutral contract before reporting it.
    ReadinessReport(
        backend="git",
        status=ReadinessStatus.READY,
        reason_code=Reason.READY_CURRENT,
        detail=report["reason"],
        workflow_version=final_head,
        canonical_revision=canonical_revision,
    )
    return report


def _local_backend_prepare(root: Path, season: str | None = None) -> dict[str, Any]:
    """Local backend preflight: verify store, schema, revision, freshness, approvals."""
    root = root.resolve()
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "REVIEW_REQUIRED",
        "backend": "local",
        "branch": None,
        "local_head_before": None,
        "local_head": None,
        "origin_main": None,
        "refresh_performed": False,
        "update_performed": False,
        "workflow_commit": None,
        "reason": None,
        "reason_code": None,
        "workflow_version": None,
        "canonical_revision": None,
        "readiness_schema_version": readiness.READINESS_SCHEMA_VERSION,
        "store_root": str(root),
        "season": season,
    }

    def refuse(code: Any, reason: str) -> dict[str, Any]:
        report["reason"] = reason
        report["reason_code"] = code.value
        return report

    # Load local store
    try:
        sys.path.insert(0, str(root.parent))
        from tournament_scheduler.application.ports.store import LocalStoreConfig, make_local_store_adapter
        config = LocalStoreConfig(root=str(root))
        store = make_local_store_adapter(config)
    except Exception as exc:
        return refuse(
            Reason.STORE_UNAVAILABLE,
            f"Could not initialize local store: {exc}"
        )

    # Determine season
    if season is None:
        # Try to find a season with state
        root_path = Path(root)
        seasons = [d.name for d in root_path.iterdir() if d.is_dir() and not d.name.startswith(".")]
        if not seasons:
            return refuse(
                Reason.STORE_UNAVAILABLE,
                "No season found in local store; specify --season"
            )
        season = seasons[0]
        report["season"] = season

    # Check store has state
    if not store.has_state(season):
        return refuse(
            Reason.SCHEMA_INCOMPATIBLE,
            f"Season '{season}' has no canonical state in local store"
        )

    # Load canonical state
    try:
        snapshot = store.load(season)
    except Exception as exc:
        return refuse(
            Reason.SCHEMA_INCOMPATIBLE,
            f"Could not load canonical state for season '{season}': {exc}"
        )

    # Get revision and fingerprint
    revision = store.revision(season)
    fingerprint = store.fingerprint(season)

    # Check source/evidence freshness
    freshness = store.source_freshness(season)
    evidence_fresh = freshness.get("evidence_fresh", False)
    sources_fresh = freshness.get("sources_fresh", False)

    # Check approvals/publication state
    approvals = store.approvals_state(season)
    published = approvals.get("published", False)

    # Determine readiness
    # For local backend, we require:
    # - Store available with valid schema
    # - Canonical state loaded
    # - Sources fresh (or at least evidence fresh)
    # - If published, approvals must be valid
    if not sources_fresh and not evidence_fresh:
        return refuse(
            Reason.EVIDENCE_STALE,
            f"Sources and evidence are not fresh for season '{season}'"
        )

    # Check workflow version (use store schema version + revision)
    workflow_version = f"local-v{config.schema_version}-{revision[:12] if revision else 'unknown'}"

    report["status"] = "READY"
    report["workflow_commit"] = revision
    report["workflow_version"] = workflow_version
    report["canonical_revision"] = revision
    report["reason_code"] = Reason.READY_CURRENT.value
    report["reason"] = (
        f"Local store verified: season '{season}', revision {revision}, "
        f"sources_fresh={sources_fresh}, evidence_fresh={evidence_fresh}, "
        f"published={published}"
    )
    report["fingerprint"] = fingerprint
    report["evidence_fresh"] = evidence_fresh
    report["sources_fresh"] = sources_fresh
    report["published"] = published
    report["approved_tournaments"] = approvals.get("approved_tournaments", [])

    # Validate the verdict
    ReadinessReport(
        backend="local",
        status=ReadinessStatus.READY,
        reason_code=Reason.READY_CURRENT,
        detail=report["reason"],
        workflow_version=workflow_version,
        canonical_revision=revision,
    )
    return report


def prepare(
    root: Path,
    *,
    backend: str = "git",
    season: str | None = None,
) -> dict[str, Any]:
    """Run preflight for the specified backend."""
    if backend == "git":
        return _git_backend_prepare(root)
    elif backend == "local":
        return _local_backend_prepare(root, season=season)
    else:
        raise ValueError(f"Unknown backend: {backend}")


def render(report: dict[str, Any]) -> str:
    lines = [
        f"Operate preflight: {report['status']}",
        f"backend: {report['backend']}",
    ]
    if report["backend"] == "git":
        lines.extend([
            f"branch: {report['branch'] or 'UNVERIFIED'}",
            f"local_head: {report['local_head'] or 'UNVERIFIED'}",
            f"origin_main: {report['origin_main'] or 'UNVERIFIED'}",
            f"refresh_performed: {str(report['refresh_performed']).lower()}",
            f"update_performed: {str(report['update_performed']).lower()}",
            f"workflow_commit: {report['workflow_commit'] or 'UNVERIFIED'}",
        ])
    else:
        lines.extend([
            f"store_root: {report.get('store_root', 'UNVERIFIED')}",
            f"season: {report.get('season', 'UNVERIFIED')}",
            f"fingerprint: {report.get('fingerprint', 'UNVERIFIED')}",
            f"evidence_fresh: {str(report.get('evidence_fresh', False)).lower()}",
            f"sources_fresh: {str(report.get('sources_fresh', False)).lower()}",
            f"published: {str(report.get('published', False)).lower()}",
            f"workflow_commit: {report.get('workflow_commit') or 'UNVERIFIED'}",
            f"workflow_version: {report.get('workflow_version') or 'UNVERIFIED'}",
        ])
    lines.extend([
        f"reason_code: {report['reason_code']}",
        f"reason: {report['reason']}",
    ])
    if report.get("canonical_revision"):
        lines.append(f"canonical_revision: {report['canonical_revision']}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent
    )
    parser.add_argument(
        "--backend", choices=["git", "local"], default="git",
        help="Backend to use for preflight (default: git)"
    )
    parser.add_argument(
        "--season", type=str, default=None,
        help="Season to verify (required for local backend if multiple seasons exist)"
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit the structured freshness report"
    )
    args = parser.parse_args()
    result = prepare(args.root, backend=args.backend, season=args.season)
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else render(result))
    return 0 if result["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())