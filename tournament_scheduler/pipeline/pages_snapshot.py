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
    _branch_exists_locally,
    _remote_url,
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


def _resolve_authoritative_sha(repo_root: str, *, remote: str, branch: str) -> str | None:
    """Fetch *branch* from the configured remote and return its commit sha.

    A configured remote is authoritative: if it cannot be refreshed the result
    is ``None`` (never a possibly stale local branch). Only with no remote at all
    does a local branch stand in (local-only publication/test repositories).
    """

    if remote and _remote_url(repo_root, remote):
        if _git(["fetch", remote, branch], cwd=repo_root).returncode != 0:
            return None
        ref = "FETCH_HEAD"
    elif _branch_exists_locally(repo_root, branch):
        ref = branch
    else:
        return None
    proc = _git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo_root)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def recorded_pages_commits(repo_root: str, main_sha: str) -> set[str]:
    """Every ``pages_commit`` recorded on the refreshed *main* commit.

    Only evidence reachable from *main_sha* counts: an uncommitted file or an
    unmerged feature branch cannot satisfy the guard. A publication is recorded
    when its ``evidence/publications/*`` entry exists there, which covers a
    checkpointed publication and a skipped one retained by a merged
    reconciliation PR (#896/#902). Raises ``RuntimeError`` if main cannot be read.
    """

    tree = _git(["ls-tree", "-r", "--name-only", main_sha, "season/"], cwd=repo_root)
    if tree.returncode != 0:
        raise RuntimeError(f"cannot list evidence on main: {tree.stderr.strip()}")
    commits: set[str] = set()
    for name in tree.stdout.splitlines():
        if not (
            name.startswith("season/")
            and "/evidence/publications/" in name
            and name.endswith("/publication_evidence.json")
        ):
            continue
        shown = _git(["show", f"{main_sha}:{name}"], cwd=repo_root)
        if shown.returncode != 0:
            raise RuntimeError(f"cannot read recorded evidence {name} on main")
        try:
            payload = json.loads(shown.stdout)
        except ValueError as exc:
            raise RuntimeError(f"recorded evidence {name} on main is malformed") from exc
        commit = str(payload.get("pages_commit") or "").strip() if isinstance(payload, dict) else ""
        if commit:
            commits.add(commit)
    return commits


def find_unrecorded_publications(
    *,
    repo_dir: str = ".",
    branch: str = "gh-pages",
    remote: str = "origin",
    main_branch: str = "main",
) -> list[dict[str, str]]:
    """Season publications on *branch* newer than the newest one recorded on main.

    Fails closed: an uninspectable repository, ``gh-pages`` or ``main``, a failed
    git command, or existing publications with no matching recorded evidence all
    raise ``RuntimeError`` rather than reporting a clean history. Returns ``[]``
    only when the history is proven clean (no season publication on the branch,
    or the newest one is recorded); otherwise the newer unrecorded commits.
    """

    try:
        repo_root = _require_git_repo_root(repo_dir)
    except PagesPublishError as exc:
        raise RuntimeError(f"publication history unverified: not a git repository ({exc})") from exc
    pages_sha = _resolve_authoritative_sha(repo_root, remote=remote, branch=branch)
    if pages_sha is None:
        raise RuntimeError(f"publication history unverified: '{branch}' could not be refreshed or inspected")
    main_sha = _resolve_authoritative_sha(repo_root, remote=remote, branch=main_branch)
    if main_sha is None:
        raise RuntimeError(
            f"publication history unverified: '{main_branch}' could not be refreshed, so recorded evidence cannot be read"
        )
    log = _git(["log", "--format=%H%x09%s", "--grep", "Publish season run", pages_sha], cwd=repo_root)
    if log.returncode != 0:
        raise RuntimeError(f"publication history unverified: git log failed: {log.stderr.strip()}")
    published = [line.partition("\t")[::2] for line in log.stdout.splitlines() if line.strip()]
    if not published:
        return []
    recorded = recorded_pages_commits(repo_root, main_sha)
    unrecorded: list[dict[str, str]] = []
    for sha, subject in published:
        if any(sha == r or sha.startswith(r) or r.startswith(sha) for r in recorded):
            return unrecorded
        unrecorded.append({"commit": sha, "subject": subject})
    raise RuntimeError(
        f"publication history unverified: '{branch}' has {len(published)} season publication(s) "
        f"but none is recorded on '{main_branch}' (newest {published[0][0][:10]})"
    )


def assert_no_unrecorded_publications(*, repo_dir: str = ".", branch: str = "gh-pages") -> None:
    """Refuse (RuntimeError) on an unrecorded or unverifiable season publication history."""

    unrecorded = find_unrecorded_publications(repo_dir=repo_dir, branch=branch)
    if unrecorded:
        listing = ", ".join(f"{i['commit'][:10]} ({i['subject']})" for i in unrecorded)
        raise RuntimeError(
            f"Refusing publication: '{branch}' holds season publication(s) newer than the "
            f"newest one recorded on main: {listing}. Merge the checkpoint PR that records it "
            "(or a merged reconciliation PR that supersedes it and retains its "
            "evidence/publications entry) before publishing again."
        )
