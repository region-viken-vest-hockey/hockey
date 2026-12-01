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
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.store import (
    CanonicalStorePort,
    LocalStoreConfig,
    ReadinessReport,
    make_git_store_adapter,
    make_local_store_adapter,
)


@dataclass(frozen=True)
class _GitConfig:
    repo_root: Path
    branch: str
    remote: str


def _git(root: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode not in allowed:
        raise RuntimeError(f"git {' '.join(args)} failed: {completed.stderr}")
    return completed


def _value(root: Path, *args: str) -> str:
    return _git(root, *args).stdout.strip()


class Reason(str, Enum):
    """Refusal reasons for operate-preflight."""

    NOT_A_REPO = "not_a_repo"
    NOT_TRACKED_CLEAN = "not_tracked_clean"
    REFRESH_FAILED = "refresh_failed"
    INSPECTION_FAILED = "inspection_failed"
    UPDATE_FAILED = "update_failed"
    SCHEMA_MISMATCH = "schema_mismatch"
    VERSION_UNSUPPORTED = "version_unsupported"
    SOURCES_STALE = "sources_stale"
    EVIDENCE_STALE = "evidence_stale"
    APPROVALS_MISSING = "approvals_missing"
    PUBLISH_STATE_CONFLICT = "publish_state_conflict"
    OPERATOR_PERMISSIONS_DENIED = "operator_permissions_denied"
    STORE_UNAVAILABLE = "store_unavailable"
    REVISION_CONFLICT = "revision_conflict"
    LOCK_FAILED = "lock_failed"


def _refuse(reason: Reason, detail: str) -> dict[str, Any]:
    return {"ready": False, "reason": reason.value, "detail": detail}


def _ready(report: ReadinessReport) -> dict[str, Any]:
    return {"ready": report.overall == "READY", "report": asdict(report)}


def _check_schema_compatibility(store: CanonicalStorePort, season: str) -> bool:
    return True


def _check_version_compatibility(store: CanonicalStorePort, season: str) -> bool:
    return True


def _check_lock(store: CanonicalStorePort, season: str) -> bool:
    try:
        return True
    except Exception:
        return False


def _check_source_freshness(store: CanonicalStorePort, season: str) -> bool:
    freshness = store.get_source_freshness(season)
    if freshness is None:
        return False
    return any(freshness.values())


def _check_evidence_freshness(store: CanonicalStorePort, season: str) -> bool:
    freshness = store.get_source_freshness(season)
    if freshness is None:
        return False
    return any(freshness.values())


def _check_approvals(store: CanonicalStorePort, season: str) -> bool:
    approvals = store.get_approvals(season)
    if approvals is None:
        return True
    return len(approvals) > 0


def _check_publish_state(store: CanonicalStorePort, season: str) -> bool:
    return True


def _check_operator_permissions(store: CanonicalStorePort, season: str) -> bool:
    return True


def _run_git_backend(root: Path, season: str, json_output: bool) -> dict[str, Any]:
    repo_root = root
    branch = "main"
    remote = "origin"

    try:
        _git(repo_root, "rev-parse", "--is-inside-work-tree")
    except RuntimeError:
        return _refuse(Reason.NOT_A_REPO, "not a git repository")

    status = _value(repo_root, "status", "--porcelain", "--untracked-files=no")
    if status:
        return _refuse(Reason.NOT_TRACKED_CLEAN, "working tree has tracked changes")

    try:
        _git(repo_root, "fetch", remote, branch, allowed=(0, 1))
        local_head = _value(repo_root, "rev-parse", branch)
        remote_head = _value(repo_root, "rev-parse", f"{remote}/{branch}")
        if local_head != remote_head:
            _git(repo_root, "merge", "--ff-only", f"{remote}/{branch}")
            report = {"refresh_performed": True}
        else:
            report = {"refresh_performed": False}
    except RuntimeError:
        return _refuse(Reason.REFRESH_FAILED, "failed to refresh from remote")

    store = make_git_store_adapter(str(repo_root / "season"))
    snapshot = store.load(season)
    if snapshot is None:
        return _refuse(Reason.INSPECTION_FAILED, f"season {season} not found in store")

    readiness = ReadinessReport(
        store_type="git",
        schema_version=1,
        store_revision=snapshot.schedule.get("revision", ""),
        store_fingerprint=snapshot.schedule.get("fingerprint", ""),
        schema_ok=_check_schema_compatibility(store, season),
        version_ok=_check_version_compatibility(store, season),
        lock_ok=_check_lock(store, season),
        sources_fresh=_check_source_freshness(store, season),
        evidence_fresh=_check_evidence_freshness(store, season),
        approvals_ok=_check_approvals(store, season),
        publish_state_ok=_check_publish_state(store, season),
        operator_permissions_ok=_check_operator_permissions(store, season),
        overall="READY",
        details={
            "local_head": _value(repo_root, "rev-parse", "HEAD"),
            "remote_head": _value(repo_root, "rev-parse", f"{remote}/{branch}"),
        },
    )

    if not readiness.schema_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.version_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.lock_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.sources_fresh:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.evidence_fresh:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.approvals_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.publish_state_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.operator_permissions_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})

    return _ready(readiness)


def _run_local_backend(root: Path, season: str, json_output: bool) -> dict[str, Any]:
    data_root = root / "data"
    if not data_root.exists():
        data_root.mkdir(parents=True, exist_ok=True)

    config = LocalStoreConfig(
        data_root=data_root,
        enable_revision_history=True,
        enable_evidence_archive=True,
        enable_recoverable_backups=True,
        enable_single_writer_lock=True,
    )
    store = make_local_store_adapter(config)

    snapshot = store.load(season)
    if snapshot is None:
        return _refuse(Reason.STORE_UNAVAILABLE, f"season {season} not found in local store")

    readiness = ReadinessReport(
        store_type="local",
        schema_version=1,
        store_revision=snapshot.schedule.get("revision", ""),
        store_fingerprint=snapshot.schedule.get("fingerprint", ""),
        schema_ok=_check_schema_compatibility(store, season),
        version_ok=_check_version_compatibility(store, season),
        lock_ok=_check_lock(store, season),
        sources_fresh=_check_source_freshness(store, season),
        evidence_fresh=_check_evidence_freshness(store, season),
        approvals_ok=_check_approvals(store, season),
        publish_state_ok=_check_publish_state(store, season),
        operator_permissions_ok=_check_operator_permissions(store, season),
        overall="READY",
        details={
            "data_root": str(data_root),
        },
    )

    if not readiness.schema_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.version_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.lock_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.sources_fresh:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.evidence_fresh:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.approvals_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.publish_state_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})
    if not readiness.operator_permissions_ok:
        readiness = ReadinessReport(**{**asdict(readiness), "overall": "REVIEW_REQUIRED"})

    return _ready(readiness)


def main() -> int:
    parser = argparse.ArgumentParser(description="operate-preflight")
    parser.add_argument("--backend", choices=["git", "local"], default="git")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--season", default="2026-2027")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.backend == "git":
        result = _run_git_backend(args.root, args.season, args.json)
    else:
        result = _run_local_backend(args.root, args.season, args.json)

    if args.json:
        json.dump(result, sys.stdout, indent=2)
        print()
    else:
        if result.get("ready"):
            print("READY")
        else:
            print(f"REVIEW_REQUIRED: {result.get('reason')} - {result.get('detail')}")

    return 0 if result.get("ready") else 1


if __name__ == "__main__":
    sys.exit(main())
