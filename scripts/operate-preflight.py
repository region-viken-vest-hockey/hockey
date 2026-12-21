#!/usr/bin/env python3
"""Refresh and verify the committed workflow contract used by ``operate``.

This gate updates a tracked-clean local ``main`` only by fast-forwarding it to
the freshly fetched ``origin/main``. Unrelated untracked artifacts are allowed;
Git still refuses a merge that would overwrite one. The gate never resets,
reverts, cleans, stashes, or otherwise discards local work.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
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


_BOOKKEEPING_FILE = (
    Path(__file__).resolve().parent.parent
    / "tournament_scheduler"
    / "infrastructure"
    / "canonical_season_export_bookkeeping.py"
)


def _load_bookkeeping() -> Any:
    """Load the stdlib-only export-bookkeeping classifier (#1041)."""
    spec = importlib.util.spec_from_file_location("rvv_export_bookkeeping", _BOOKKEEPING_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


readiness = _load_readiness()
bookkeeping = _load_bookkeeping()
Reason = readiness.ReadinessReason
BACKEND = "git"


def _git(
    root: Path, *args: str, allowed: tuple[int, ...] = (0,)
) -> subprocess.CompletedProcess[str]:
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


def _tracked_dirty(root: Path) -> list[tuple[str, str]]:
    """Dirty tracked entries as ``(XY, path)``; untracked files are ignored."""
    out = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames").stdout
    return [(entry[:2], entry[3:]) for entry in out.split("\0") if entry]


def _export_bookkeeping(root: Path, entries: list[tuple[str, str]]) -> Any:
    """Classify dirty entries against HEAD and the working tree (fails closed)."""

    def head(path: str) -> str | None:
        done = _git(root, "show", f"HEAD:{path}", allowed=(0, 128))
        return done.stdout if done.returncode == 0 else None

    def worktree(path: str) -> str | None:
        try:
            return (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    return bookkeeping.classify_export_bookkeeping(entries, head, worktree)


def prepare(root: Path) -> dict[str, Any]:
    """Fetch ``origin/main`` and safely make a clean local main current."""
    root = root.resolve()
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "REVIEW_REQUIRED",
        "branch": None,
        "local_head_before": None,
        "local_head": None,
        "origin_main": None,
        "refresh_performed": False,
        "update_performed": False,
        "workflow_commit": None,
        "reason": None,
        "reason_code": None,
        "backend": BACKEND,
        "workflow_version": None,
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
        dirty_entries = _tracked_dirty(root)
        tracked_dirty = bool(dirty_entries)
        export_only = _export_bookkeeping(root, dirty_entries) if dirty_entries else None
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
    if tracked_dirty and not (export_only and export_only.verified):
        return refuse(
            Reason.LOCAL_CHANGES,
            "Tracked files or the index are dirty; no automatic stash, reset, "
            "revert, clean, or update was attempted."
        )
    if tracked_dirty and report["local_head"] != report["origin_main"]:
        return refuse(
            Reason.LOCAL_CHANGES,
            "Only export bookkeeping is dirty, but local main is not at origin/main; "
            "no update was attempted over a dirty tree. Commit or discard the export "
            "bookkeeping deliberately first."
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
        final_entries = _tracked_dirty(root)
        final_export_only = _export_bookkeeping(root, final_entries) if final_entries else None
        final_tracked_dirty = bool(final_entries) and not (
            final_export_only and final_export_only.verified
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

    report["status"] = "READY"
    report["workflow_commit"] = final_head
    report["workflow_version"] = final_head
    ready_reason = Reason.READY_CURRENT
    report["export_bookkeeping_paths"] = []
    report["reason"] = (
        "Local main is tracked-clean and equals the freshly fetched origin/main."
    )
    if final_entries:
        # Verified export-only bookkeeping (#1041): canonical placements and the
        # canonical revision are unchanged, so the workflow contract is intact.
        ready_reason = Reason.READY_EXPORT_BOOKKEEPING
        report["export_bookkeeping_paths"] = list(final_export_only.paths)
        report["reason"] = (
            "Local main equals the freshly fetched origin/main; the only tracked changes are "
            "export freshness bookkeeping from `season export` ("
            + ", ".join(final_export_only.paths)
            + "). Commit them with the next checkpoint or discard and re-export."
        )
    report["reason_code"] = ready_reason.value
    # Validate the verdict against the backend-neutral contract before reporting it.
    readiness.ReadinessReport(
        backend=BACKEND,
        status=readiness.ReadinessStatus.READY,
        reason_code=ready_reason,
        detail=report["reason"],
        workflow_version=final_head,
    )
    return report


def render(report: dict[str, Any]) -> str:
    return "\n".join(
        (
            f"Operate preflight: {report['status']}",
            f"branch: {report['branch'] or 'UNVERIFIED'}",
            f"local_head: {report['local_head'] or 'UNVERIFIED'}",
            f"origin_main: {report['origin_main'] or 'UNVERIFIED'}",
            f"refresh_performed: {str(report['refresh_performed']).lower()}",
            f"update_performed: {str(report['update_performed']).lower()}",
            f"workflow_commit: {report['workflow_commit'] or 'UNVERIFIED'}",
            f"reason_code: {report['reason_code']}",
            f"reason: {report['reason']}",
            *(f"export_bookkeeping: {path}" for path in report.get("export_bookkeeping_paths") or ()),
        )
    )


def prepare_local(root: Path, season: str) -> dict[str, Any]:
    """Use the existing local workspace readiness owner, without Git or refresh."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    try:
        from tournament_scheduler.application.ports.store_config import LocalStoreConfig
        from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
        from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
        from tournament_scheduler.local_api.readiness import LocalWorkspaceReadiness
        if not (root / "store_manifest.json").is_file():
            raise FileNotFoundError("Local store manifest is missing")
        store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=root))
        service = CanonicalSeasonService(store=store)
        report = LocalWorkspaceReadiness(service, season, root).check().to_dict()
    except Exception as exc:
        report = readiness.ReadinessReport(
            backend="local", status=readiness.ReadinessStatus.REVIEW_REQUIRED,
            reason_code=Reason.STORE_UNAVAILABLE,
            detail=f"Local workspace could not be verified ({type(exc).__name__})",
        ).to_dict()
    # Keep the local backend's transport vocabulary while using one verdict owner.
    return {**report, "store_type": "local", "overall": report["status"],
            "ready": report["status"] == "READY"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit the structured freshness report"
    )
    parser.add_argument("--backend", choices=("git", "local"), default="git")
    parser.add_argument("--season")
    args = parser.parse_args()
    if args.backend == "local" and not args.season:
        parser.error("--season is required with --backend local")
    result = prepare(args.root) if args.backend == "git" else prepare_local(args.root, args.season)
    text = render(result) if args.backend == "git" else f"Operate preflight: {result['status']}\n{result['detail']}"
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else text)
    return 0 if result["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
