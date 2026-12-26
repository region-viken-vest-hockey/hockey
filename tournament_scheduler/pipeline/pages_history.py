"""Public publication history page for the GitHub Pages site (issue #798).

:mod:`pages_publish` writes the page into the ``gh-pages`` worktree before each
publish or rollback commit. The page is derived from the publication log that
the branch already keeps (one commit per publish or rollback), so no separate
store exists.

Only public-safe fields are rendered: publication time, run id, kind and the
bundle fingerprint. Source export paths and commit shas are deliberately left out.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .pages_history_view import published_season_index, render_history_page
from .publication_change_pages import change_page_href, write_change_pages

HISTORY_DIRECTORY = "history"

# Subjects carry the publication scope ("season" or "activities"). Subjects written before scopes
# existed have no scope group; their scope is "" and they are shown as unclassified, never guessed.
PUBLISH_COMMIT_RE = re.compile(r"^Publish (?:(season|activities) )?run (\S+)$")
ROLLBACK_COMMIT_RE = re.compile(r"^Rollback latest to (?:(season|activities) )?run (\S+)$")

# ``git(args, cwd=...)`` -> CompletedProcess, supplied by pages_publish.
GitRunner = Callable[..., subprocess.CompletedProcess]


class PublicationHistoryError(RuntimeError):
    """The existing publication log could not be read, so history must not be rewritten."""


def _canonical_time(value: str) -> str:
    """ISO-8601 UTC with an explicit ``+00:00`` offset, at second resolution."""
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="seconds")


def commit_subject(kind: str, run_id: str, scope: str) -> str:
    """The commit subject that records *kind* of publication for *run_id* in *scope*."""
    label = f"{scope} " if scope else ""
    if kind == "publish":
        return f"Publish {label}run {run_id}"
    return f"Rollback latest to {label}run {run_id}"


def publication_log(git: GitRunner, cwd: str) -> list[dict[str, str]]:
    """Newest-first ``{date, kind, run_id, scope, fingerprint}`` entries from HEAD's log in *cwd*.

    The commit log does not carry the bundle fingerprint, so ``fingerprint`` is
    left empty here; :func:`write_history_page` fills it for the current entry.
    Returns an empty list only when HEAD has no commits yet (the first publish on
    an orphan branch). If HEAD exists but its log cannot be read, raises
    :class:`PublicationHistoryError` rather than returning a partial history.
    """
    if git(["rev-parse", "--verify", "--quiet", "HEAD"], cwd=cwd).returncode != 0:
        return []
    proc = git(["log", "HEAD", "--date=iso-strict", "--format=%ad%x1f%s"], cwd=cwd)
    if proc.returncode != 0:
        raise PublicationHistoryError(f"kunne ikke lese publiseringsloggen: {proc.stderr.strip()}")
    entries: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) != 2:
            continue
        date, subject = parts
        # git prints UTC as "Z" on some hosts and "+00:00" on others. Normalise so the
        # publication time is the same string everywhere it is compared.
        date = _canonical_time(date)
        publish_match = PUBLISH_COMMIT_RE.match(subject)
        rollback_match = ROLLBACK_COMMIT_RE.match(subject)
        if publish_match:
            entries.append(
                {"date": date, "kind": "publish", "run_id": publish_match.group(2),
                 "scope": publish_match.group(1) or "", "fingerprint": ""}
            )
        elif rollback_match:
            entries.append(
                {"date": date, "kind": "rollback", "run_id": rollback_match.group(2),
                 "scope": rollback_match.group(1) or "", "fingerprint": ""}
            )
    return entries


def commit_times(git: GitRunner, cwd: str) -> dict[str, str]:
    """Publication time of every commit on the branch, as :func:`publication_log` states it."""
    proc = git(["log", "HEAD", "--date=iso-strict", "--format=%H%x1f%ad"], cwd=cwd)
    lines = proc.stdout.splitlines() if proc.returncode == 0 else []
    return {sha: _canonical_time(date) for sha, _, date in (line.partition("\x1f") for line in lines) if date}


def publish_scopes(git: GitRunner, cwd: str, run_id: str) -> set[str]:
    """The scopes that *run_id* was published under, from the publication log. ``""`` means unclassified."""
    return {entry["scope"] for entry in publication_log(git, cwd) if entry["kind"] == "publish" and entry["run_id"] == run_id}


def season_run_id(branch_root: Path) -> str | None:
    """The run id of the published season (``latest/_season_meta.json``), or ``None`` when absent."""
    try:
        pointer = json.loads((branch_root / "latest" / "_season_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(pointer, dict) or not pointer.get("run_id"):
        return None
    return str(pointer["run_id"])


def _latest_fingerprint(branch_root: Path) -> str:
    """Bundle fingerprint of the content currently under ``latest/``, or ``""``."""
    try:
        meta = json.loads((branch_root / "latest" / "_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(meta.get("bundle_fingerprint", "")) if isinstance(meta, dict) else ""


def _publication_time(prior: list[dict[str, str]]) -> str:
    """Current UTC time, strictly later than the newest publication on the branch.

    Publication times are the event identity that verification matches, so two
    publications must never share one. The clock has one-second resolution, so a
    publish that follows another within the same second is bumped to the next
    second instead of relying on the clock to have moved.
    """
    when = datetime.now(timezone.utc).replace(microsecond=0)
    if prior:
        newest = datetime.fromisoformat(prior[0]["date"])
        if when <= newest:
            when = newest + timedelta(seconds=1)
    return when.isoformat(timespec="seconds")


def write_history_page(
    branch_root: Path, *, run_id: str, kind: str, git: GitRunner, record: bool, scope: str = "",
    season_root: Path | None = None, pending_changes: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Write ``/history/index.html`` in the worktree.

    ``record=True``: the publication changed the branch, so it is prepended as a
    new event. ``record=False``: nothing changed, and the page only backfills
    history from the existing log (for example a branch published before this
    page existed). Either way the current entry carries the fingerprint of the
    content under ``latest/``, so verification can tell a cached older page apart.

    The change pages under ``history/changes/`` are written first, from the evidence
    retained under *season_root* and from *pending_changes* for the publication being
    recorded, so the list only links pages that exist.

    Returns ``(commit_time, published_at)``. ``commit_time`` (ISO-8601 UTC) is the
    author date the caller must commit with (``git commit --date``), because
    :func:`publication_log` reads the author date. ``published_at`` is the current
    entry's date: the identity of this publication event, which verification
    matches against the history page.
    """
    prior = publication_log(git, str(branch_root))
    when = _publication_time(prior)
    fingerprint = _latest_fingerprint(branch_root)
    if record:
        entries = compose_history(prior, run_id=run_id, kind=kind, date=when, fingerprint=fingerprint, scope=scope)
        published_at = when
    else:
        entries = [dict(entry) for entry in prior]
        if entries:
            entries[0]["fingerprint"] = fingerprint
        published_at = entries[0]["date"] if entries else when
    history_dir = branch_root / HISTORY_DIRECTORY
    history_dir.mkdir(parents=True, exist_ok=True)
    season_run = season_run_id(branch_root)
    current = published_season_index(entries, season_run)
    write_change_pages(
        history_dir,
        season_root=season_root,
        commit_times=lambda: commit_times(git, str(branch_root)),
        pending=pending_changes if record else None,
        pending_time=when,
        current_time=entries[current]["date"] if current is not None else "",
    )
    for entry in entries:
        entry["changes_href"] = change_page_href(history_dir, entry["date"])
    (history_dir / "index.html").write_text(
        render_history_page(entries, season_run_id=season_run), encoding="utf-8"
    )
    return when, published_at


def compose_history(
    prior: Iterable[Mapping[str, str]],
    *,
    run_id: str,
    kind: str,
    date: str,
    fingerprint: str = "",
    scope: str = "",
) -> list[dict[str, str]]:
    """Return newest-first entries with the new publication prepended.

    *prior* is the existing publication log, newest first. This always adds an
    entry: whether a publication is a no-op is decided by its content change
    before the history is written, never by comparing run ids.
    """
    entries = [
        {
            "date": str(entry.get("date", "")),
            "kind": str(entry.get("kind", "")),
            "run_id": str(entry.get("run_id", "")),
            "scope": str(entry.get("scope", "")),
            "fingerprint": str(entry.get("fingerprint", "")),
        }
        for entry in prior
    ]
    return [
        {"date": date, "kind": kind, "run_id": run_id, "scope": scope, "fingerprint": fingerprint},
        *entries,
    ]
