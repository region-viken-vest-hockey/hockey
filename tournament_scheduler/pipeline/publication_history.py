"""Publish-time check that gh-pages holds no unrecorded season publication (#907).

Read-only: refreshes the authoritative remote targets and inspects them with git
plumbing. Recorded evidence is read from the refreshed ``main`` commit only.
"""

from __future__ import annotations

import json
import re

from .pages_history import commit_subject
from .pages_publish import (
    PagesPublishError,
    _branch_exists_locally,
    _git,
    _remote_url,
    _require_git_repo_root,
)


_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def _resolve_authoritative_sha(repo_root: str, *, remote: str, branch: str) -> tuple[str | None, bool]:
    """Return ``(sha, proven_absent)`` for *branch* on the authoritative target.

    A configured remote is authoritative: its branch is listed first
    (``ls-remote``), so a branch that is *proven absent* is told apart from a
    remote that cannot be reached; a reachable branch is then fetched. Only with
    no remote at all does a local branch stand in. ``(None, False)`` means
    unverifiable, ``(None, True)`` means the branch provably does not exist.
    """

    if remote and _remote_url(repo_root, remote):
        listed = _git(["ls-remote", "--heads", remote, branch], cwd=repo_root)
        if listed.returncode != 0:
            return None, False
        if not listed.stdout.strip():
            return None, True
        if _git(["fetch", remote, branch], cwd=repo_root).returncode != 0:
            return None, False
        ref = "FETCH_HEAD"
    elif _branch_exists_locally(repo_root, branch):
        ref = branch
    else:
        return None, True
    proc = _git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo_root)
    sha = proc.stdout.strip() if proc.returncode == 0 else ""
    return (sha, False) if sha else (None, False)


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
        nested = payload.get("publication_evidence") if isinstance(payload, dict) else None
        commit = str(nested.get("pages_commit") or "").strip() if isinstance(nested, dict) else ""
        if not commit:
            raise RuntimeError(f"recorded evidence {name} on main has no publication_evidence.pages_commit")
        if not _FULL_SHA.fullmatch(commit):
            raise RuntimeError(
                f"recorded evidence {name} on main has a malformed pages_commit {commit!r} (need a full 40-hex sha)"
            )
        commits.add(commit)
    return commits


def find_unrecorded_publications(
    *,
    repo_dir: str = ".",
    branch: str = "gh-pages",
    remote: str = "origin",
    main_branch: str = "main",
) -> tuple[list[dict[str, str]], str | None]:
    """Season publications on *branch* with no evidence entry recorded on main.

    Returns ``(unrecorded, pages_sha)``; *pages_sha* is the verified branch tip
    (``None`` when the branch is proven absent, i.e. a genuine first publication).
    Fails closed: an uninspectable repository, ``gh-pages`` or ``main``, a failed
    git command, malformed evidence, or existing publications with no matching
    recorded evidence raise ``RuntimeError`` rather than reporting a clean history.
    """

    try:
        repo_root = _require_git_repo_root(repo_dir)
    except PagesPublishError as exc:
        raise RuntimeError(f"publication history unverified: not a git repository ({exc})") from exc
    pages_sha, pages_absent = _resolve_authoritative_sha(repo_root, remote=remote, branch=branch)
    if pages_sha is None:
        if pages_absent:
            return [], None
        raise RuntimeError(f"publication history unverified: '{branch}' could not be refreshed or inspected")
    main_sha, _ = _resolve_authoritative_sha(repo_root, remote=remote, branch=main_branch)
    if main_sha is None:
        raise RuntimeError(
            f"publication history unverified: '{main_branch}' could not be refreshed, so recorded evidence cannot be read"
        )
    log = _git(["log", "--format=%H%x09%s", "--grep", "Publish season run", pages_sha], cwd=repo_root)
    if log.returncode != 0:
        raise RuntimeError(f"publication history unverified: git log failed: {log.stderr.strip()}")
    published = [line.partition("\t")[::2] for line in log.stdout.splitlines() if line.strip()]
    if not published:
        return [], pages_sha
    recorded = recorded_pages_commits(repo_root, main_sha)
    # Every season publication must be recorded, not just the newest: a skipped
    # checkpoint older than a recorded one is still a publication main never saw.
    unrecorded = [
        {"commit": sha, "subject": subject} for sha, subject in published if sha not in recorded
    ]
    return unrecorded, pages_sha


def assert_no_unrecorded_publications(
    *,
    repo_dir: str = ".",
    branch: str = "gh-pages",
    remote: str = "origin",
    resumed_run_id: str | None = None,
) -> str | None:
    """Refuse (RuntimeError) on an unrecorded or unverifiable season publication history.

    Returns the verified branch tip so the publisher can require that exact base
    (``expected_base_commit``), closing the gap between this check and the push.

    *resumed_run_id* is the run being published now. When the only unrecorded
    publication is that run and it is still the branch tip, this is a rerun that
    completes an interrupted publication, not a second one: its evidence cannot be on
    main before the rerun writes it. The publisher still refuses different bytes for
    the same run id.
    """

    unrecorded, pages_sha = find_unrecorded_publications(repo_dir=repo_dir, branch=branch, remote=remote)
    if resumed_run_id and unrecorded == [
        {"commit": pages_sha, "subject": commit_subject("publish", resumed_run_id, "season")}
    ]:
        return pages_sha
    if unrecorded:
        listing = ", ".join(f"{i['commit'][:10]} ({i['subject']})" for i in unrecorded)
        raise RuntimeError(
            f"Refusing publication: '{branch}' holds season publication(s) not recorded on main "
            f"(newest first): {listing}. Merge the checkpoint PR that records it "
            "(or a merged reconciliation PR that supersedes it and retains its "
            "evidence/publications entry) before publishing again."
        )
    return pages_sha
