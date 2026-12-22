"""Immutable ``/runs/<run-id>/`` snapshot verification (republish safety).

Read-only check of the retained snapshot on ``gh-pages`` that a republish or
rollback relies on. Split out of :mod:`pages_publish` to keep that module within
its file-length baseline; it never writes to the branch.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .pages_publish import (
    _GIT_TIMEOUT_SECONDS,
    PagesPublishError,
    _git,
    _refresh_and_resolve_ref,
    _require_git_repo_root,
)


def verify_published_run_snapshot(
    run_id: str,
    *,
    repo_dir: str = ".",
    branch: str = "gh-pages",
    remote: str = "origin",
    expected_bundle_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Verify one immutable ``/runs/<run_id>/`` snapshot is retained on *branch*.

    Refreshes the authoritative remote target before inspecting it (falling back
    to a local branch only when no usable remote exists, e.g. a local-only
    ``push=False`` publication). A retained snapshot is only trustworthy when its
    embedded ``_meta.json`` names the same run and the recorded public-bundle
    fingerprint, so a stale local ref or a different bundle cannot masquerade as
    the rollback target. Read-only: it fetches and inspects, never writes.

    Returns a report with ``verifiable``/``retained`` booleans and ``problems``.
    ``verifiable=False`` (not a git repo, no inspectable target) and any
    non-empty ``problems`` must be treated as blocking by callers.
    """

    report: dict[str, Any] = {
        "run_id": str(run_id or ""),
        "verifiable": False,
        "retained": False,
        "ref": None,
        "meta_run_id": None,
        "meta_bundle_fingerprint": None,
        "problems": [],
    }
    if not report["run_id"]:
        report["problems"].append("no previous run id to verify")
        return report
    try:
        repo_root = _require_git_repo_root(repo_dir)
    except PagesPublishError as exc:
        report["problems"].append(f"not a git repository: {exc}")
        return report

    compare_ref = _refresh_and_resolve_ref(repo_root, remote=remote, branch=branch)
    if compare_ref is None:
        report["problems"].append(
            f"branch '{branch}' could not be inspected locally or on remote '{remote}'"
        )
        return report
    report["verifiable"] = True
    report["ref"] = compare_ref

    entries = _git(["ls-tree", "-r", "--name-only", compare_ref, f"runs/{run_id}/"], cwd=repo_root)
    if entries.returncode != 0 or not entries.stdout.strip():
        report["problems"].append(f"no immutable /runs/{run_id}/ snapshot on '{branch}'")
        return report
    report["retained"] = True

    meta_proc = subprocess.run(
        ["git", "show", f"{compare_ref}:runs/{run_id}/_meta.json"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=_GIT_TIMEOUT_SECONDS,
    )
    if meta_proc.returncode != 0:
        report["problems"].append(
            f"/runs/{run_id}/_meta.json is missing; the retained bundle identity cannot be verified"
        )
        return report
    try:
        meta = json.loads(meta_proc.stdout)
    except json.JSONDecodeError:
        report["problems"].append(f"/runs/{run_id}/_meta.json is malformed")
        return report
    if not isinstance(meta, dict):
        report["problems"].append(f"/runs/{run_id}/_meta.json is not an object")
        return report
    report["meta_run_id"] = str(meta.get("run_id") or "")
    report["meta_bundle_fingerprint"] = str(meta.get("bundle_fingerprint") or "")
    if report["meta_run_id"] != report["run_id"]:
        report["problems"].append(
            f"/runs/{run_id}/_meta.json names run {report['meta_run_id']!r}, not the requested run"
        )
    if expected_bundle_fingerprint and report["meta_bundle_fingerprint"] != expected_bundle_fingerprint:
        report["problems"].append(
            "retained bundle fingerprint does not match the recorded publication "
            f"({report['meta_bundle_fingerprint']!r} != {expected_bundle_fingerprint!r})"
        )
    return report


def recorded_pages_commits(season_root: str | Path) -> set[str]:
    """Every ``pages_commit`` recorded in a retained publication evidence entry.

    A publication is *recorded* when its ``evidence/publications/*`` entry is
    present, which covers both a normally checkpointed publication and a skipped
    one that a merged reconciliation PR retained (#896/#902).
    """

    commits: set[str] = set()
    for path in Path(season_root).glob("*/evidence/publications/*/publication_evidence.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        commit = str(payload.get("pages_commit") or "").strip() if isinstance(payload, dict) else ""
        if commit:
            commits.add(commit)
    return commits


def find_unrecorded_publications(
    *,
    repo_dir: str = ".",
    season_root: str | Path,
    branch: str = "gh-pages",
    remote: str = "origin",
) -> list[dict[str, str]]:
    """Season publications on *branch* newer than the newest recorded one.

    Walks ``Publish season run`` commits newest first and returns those that
    precede the newest commit with a recorded evidence entry; an empty list means
    the next publish builds on a recorded one. Read-only. When nothing is recorded
    yet, or the branch cannot be inspected, there is no baseline to compare and
    the result is empty (other guards own those cases).
    """

    recorded = recorded_pages_commits(season_root)
    if not recorded:
        return []
    try:
        repo_root = _require_git_repo_root(repo_dir)
    except PagesPublishError:
        return []
    ref = _refresh_and_resolve_ref(repo_root, remote=remote, branch=branch)
    if ref is None:
        return []
    log = _git(
        ["log", "--format=%H%x09%s", "--grep", "Publish season run", ref],
        cwd=repo_root,
    )
    if log.returncode != 0:
        return []
    unrecorded: list[dict[str, str]] = []
    for line in log.stdout.splitlines():
        sha, _, subject = line.partition("\t")
        if not sha:
            continue
        if any(sha == r or sha.startswith(r) or r.startswith(sha) for r in recorded):
            return unrecorded
        unrecorded.append({"commit": sha, "subject": subject})
    # No logged publication matches any record: no comparable baseline.
    return []


def assert_no_unrecorded_publications(
    *, repo_dir: str = ".", season_root: str | Path, branch: str = "gh-pages"
) -> None:
    """Refuse (RuntimeError) when *branch* holds an unrecorded season publication."""

    unrecorded = find_unrecorded_publications(
        repo_dir=repo_dir, season_root=season_root, branch=branch
    )
    if unrecorded:
        listing = ", ".join(f"{i['commit'][:10]} ({i['subject']})" for i in unrecorded)
        raise RuntimeError(
            f"Refusing publication: '{branch}' holds season publication(s) newer than the "
            f"newest recorded one: {listing}. Merge the checkpoint PR that records it "
            "(or a merged reconciliation PR that supersedes it and retains its "
            "evidence/publications entry) before publishing again."
        )
