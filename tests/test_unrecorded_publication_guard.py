"""Publish preflight refuses a gh-pages with an unrecorded publication (#907)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tournament_scheduler.pipeline.pages_snapshot import find_unrecorded_publications


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _publish(repo: Path, run_id: str) -> str:
    (repo / f"{run_id}.txt").write_text(run_id)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", f"Publish season run {run_id}")
    return _git(repo, "rev-parse", "HEAD")


def _record(repo: Path, name: str, commit: str) -> None:
    entry = repo / "season" / "2026-2027" / "evidence" / "publications" / name
    entry.mkdir(parents=True)
    (entry / "publication_evidence.json").write_text(json.dumps({"pages_commit": commit}))


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "gh-pages")
    return repo


def _check(repo: Path):
    return find_unrecorded_publications(
        repo_dir=str(repo), season_root=repo / "season", branch="gh-pages"
    )


def test_unrecorded_newer_publication_is_named(tmp_path):
    repo = _repo(tmp_path)
    first = _publish(repo, "run-1")
    _record(repo, "a", first)
    second = _publish(repo, "run-2")

    result = _check(repo)

    assert [item["commit"] for item in result] == [second]
    assert "run-2" in result[0]["subject"]


def test_reconciled_gap_does_not_block(tmp_path):
    repo = _repo(tmp_path)
    first = _publish(repo, "run-1")
    _record(repo, "a", first)
    second = _publish(repo, "run-2")
    _record(repo, "b", second)  # retained by a merged reconciliation / checkpoint

    assert _check(repo) == []


def test_no_records_or_non_git_has_no_baseline(tmp_path):
    repo = _repo(tmp_path)
    _publish(repo, "run-1")
    assert _check(repo) == []
    assert find_unrecorded_publications(
        repo_dir=str(tmp_path / "missing"), season_root=tmp_path / "season"
    ) == []
