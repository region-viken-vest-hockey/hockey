"""Authoritative-remote behavior of the unrecorded-publication check (#907)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tournament_scheduler.pipeline import pages_publish
from tournament_scheduler.pipeline.publication_history import (
    assert_no_unrecorded_publications,
    find_unrecorded_publications,
)

_ENTRY = "season/2026-2027/evidence/publications/{name}/publication_evidence.json"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _write_evidence(repo: Path, name: str, commit: str) -> None:
    path = repo / _ENTRY.format(name=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"publication_evidence": {"pages_commit": commit}}))
    _git(repo, "add", str(path))


class Remote:
    """A bare origin plus a working clone with main and gh-pages pushed."""

    def __init__(self, tmp_path: Path) -> None:
        self.bare = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        self.local = tmp_path / "local"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.local)], check=True, capture_output=True)
        (self.local / "README.md").write_text("x\n")
        _git(self.local, "add", "README.md")
        _git(self.local, "commit", "-q", "-m", "init")
        _git(self.local, "push", "-q", "origin", "HEAD:main")

    def publish(self, run_id: str) -> str:
        exists = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/gh-pages"], cwd=self.local
        ).returncode == 0
        if exists:
            _git(self.local, "checkout", "-q", "gh-pages")
        else:
            _git(self.local, "checkout", "-q", "--orphan", "gh-pages")
            _git(self.local, "rm", "-rqf", ".")
        (self.local / f"{run_id}.txt").write_text(run_id)
        _git(self.local, "add", "-A")
        _git(self.local, "commit", "-q", "-m", f"Publish season run {run_id}")
        sha = _git(self.local, "rev-parse", "HEAD")
        _git(self.local, "push", "-q", "origin", "gh-pages")
        _git(self.local, "checkout", "-q", "main")
        return sha

    def record_on_remote_main(self, name: str, commit: str) -> None:
        _write_evidence(self.local, name, commit)
        _git(self.local, "commit", "-q", "-m", f"checkpoint {name}")
        _git(self.local, "push", "-q", "origin", "HEAD:main")


def _check(remote: Remote):
    return find_unrecorded_publications(repo_dir=str(remote.local))


def test_older_masked_gap_is_reported(tmp_path):
    r = Remote(tmp_path)
    c, b, a = r.publish("run-c"), r.publish("run-b"), r.publish("run-a")
    r.record_on_remote_main("c", c)
    r.record_on_remote_main("a", a)

    unrecorded, _ = _check(r)

    assert [u["commit"] for u in unrecorded] == [b]


def test_stale_local_main_does_not_hide_remote_evidence(tmp_path):
    r = Remote(tmp_path)
    a = r.publish("run-a")
    # Evidence lands on the remote main only; the local main is stale.
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(r.bare), str(other)], check=True, capture_output=True)
    _write_evidence(other, "a", a)
    _git(other, "commit", "-q", "-m", "checkpoint a")
    _git(other, "push", "-q", "origin", "HEAD:main")

    assert _check(r)[0] == []


def test_local_only_evidence_does_not_count(tmp_path):
    r = Remote(tmp_path)
    a = r.publish("run-a")
    _write_evidence(r.local, "a", a)
    _git(r.local, "commit", "-q", "-m", "unpushed checkpoint")

    assert [u["commit"] for u in _check(r)[0]] == [a]


def test_remote_only_publication_is_seen(tmp_path):
    r = Remote(tmp_path)
    a = r.publish("run-a")
    r.record_on_remote_main("a", a)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(r.bare), str(other)], check=True, capture_output=True)
    _git(other, "checkout", "-q", "gh-pages")
    (other / "late.txt").write_text("x")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "Publish season run run-late")
    late = _git(other, "rev-parse", "HEAD")
    _git(other, "push", "-q", "origin", "gh-pages")

    with pytest.raises(RuntimeError, match=late[:10]):
        assert_no_unrecorded_publications(repo_dir=str(r.local))


def test_unreachable_remote_fails_closed(tmp_path):
    r = Remote(tmp_path)
    r.record_on_remote_main("a", r.publish("run-a"))
    _git(r.local, "remote", "set-url", "origin", str(tmp_path / "gone.git"))

    with pytest.raises(RuntimeError, match="unverified"):
        _check(r)


def test_absent_gh_pages_is_a_proven_first_publication(tmp_path):
    r = Remote(tmp_path)
    assert _check(r) == ([], None)


@pytest.mark.parametrize("bad", ["a", "abc123", "z" * 40, "A" * 40])
def test_malformed_recorded_commit_is_rejected(tmp_path, bad):
    r = Remote(tmp_path)
    r.publish("run-a")
    r.record_on_remote_main("bad", bad)

    with pytest.raises(RuntimeError, match="malformed pages_commit"):
        _check(r)


def test_publisher_refuses_when_branch_moved_after_the_check(tmp_path):
    r = Remote(tmp_path)
    r.record_on_remote_main("a", r.publish("run-a"))
    _, verified = _check(r)
    r.publish("run-moved")  # someone publishes between the check and the push

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "season_plan.html").write_text("<h1>x</h1>")
    result = pages_publish.publish(
        export_dir=str(bundle), run_id="run-next", repo_dir=str(r.local),
        push=True, expected_base_commit=verified,
    )

    assert result.status != "ok"
    assert "Ingenting ble publisert" in result.summary


def _bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir(exist_ok=True)
    (bundle / "season_plan.html").write_text("<h1>x</h1>")
    return bundle


def test_publisher_refuses_expect_absent_when_branch_appeared(tmp_path):
    r = Remote(tmp_path)
    _, verified = _check(r)
    assert verified is None  # proven absent at check time
    r.publish("run-raced")  # the branch is created before the push

    result = pages_publish.publish(
        export_dir=str(_bundle(tmp_path)), run_id="run-next", repo_dir=str(r.local),
        push=True, expect_absent=True,
    )

    assert result.status != "ok"
    assert "Ingenting ble publisert" in result.summary


def test_publisher_refuses_when_local_branch_is_ahead_of_verified_remote_tip(tmp_path):
    r = Remote(tmp_path)
    r.record_on_remote_main("a", r.publish("run-a"))
    _, verified = _check(r)
    # Unpushed local commit on gh-pages: the remote tip is still the verified one,
    # but the commit that would be built on is not.
    _git(r.local, "checkout", "-q", "gh-pages")
    (r.local / "local-only.txt").write_text("x")
    _git(r.local, "add", "-A")
    _git(r.local, "commit", "-q", "-m", "local only")
    _git(r.local, "checkout", "-q", "main")

    result = pages_publish.publish(
        export_dir=str(_bundle(tmp_path)), run_id="run-next", repo_dir=str(r.local),
        push=True, expected_base_commit=verified,
    )

    assert result.status != "ok"
    assert "verifiserte" in result.summary


def test_publisher_still_publishes_on_the_verified_base_and_on_absent(tmp_path):
    r = Remote(tmp_path)
    _, verified = _check(r)
    first = pages_publish.publish(
        export_dir=str(_bundle(tmp_path)), run_id="run-1", repo_dir=str(r.local),
        push=True, expect_absent=verified is None,
    )
    assert first.status == "ok"
    r.record_on_remote_main("one", _git(r.local, "rev-parse", "gh-pages"))
    _, verified = _check(r)
    second = pages_publish.publish(
        export_dir=str(_bundle(tmp_path)), run_id="run-2", repo_dir=str(r.local),
        push=True, expected_base_commit=verified,
    )
    assert second.status == "ok"
