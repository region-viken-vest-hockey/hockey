"""Rerunning the same publish command completes an interrupted publication.

The bundle is pushed before the season evidence is written, so the first attempt can
leave a public bundle with no evidence. These tests use a real bare remote.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tournament_scheduler.pipeline.publication_lifecycle as publication_lifecycle
from tests.test_published_season_sealing import (
    _effective_projection,
    _publication_export,
    _tournaments_abc,
    _write_canonical,
)
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore
from tournament_scheduler.pipeline.operator_action import DEFAULT_REGISTRY
from tournament_scheduler.pipeline.pages_verify import FetchResponse
from tournament_scheduler.pipeline.publication_history import assert_no_unrecorded_publications
from tournament_scheduler.pipeline.run_manifest import RunManifest
from tournament_scheduler.publication.evidence import read_publication_evidence

SEASON = "2026-2027"
PUBLICATION = "2026-09-28T0908"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


class Workspace:
    def __init__(self, tmp_path: Path) -> None:
        self.remote = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.repo = tmp_path / "repo"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.repo)], check=True, capture_output=True)
        self.season_root = self.repo / "season"
        _write_canonical(self.season_root, _tournaments_abc())
        _git(self.repo, "add", "season")
        _git(self.repo, "commit", "-q", "-m", "season")
        _git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.export_dir = _publication_export(
            tmp_path, self.season_root, PUBLICATION, _effective_projection(self.season_root)
        )
        (self.export_dir / "season_plan.html").write_text("<h1>plan</h1>", encoding="utf-8")
        self.work_dir = tmp_path / "work"
        self.work_dir.mkdir()
        RunManifest(self.work_dir).start_run("publish the season", run_id="run")

    def fetch(self, url: str) -> FetchResponse:
        """Serve the pushed branch, as the deployed site does."""

        path = url.split("/hockey/", 1)[1]
        shown = subprocess.run(
            ["git", "show", f"gh-pages:{path}index.html" if path.endswith("/") else f"gh-pages:{path}"],
            cwd=self.remote, capture_output=True, text=True,
        )
        return FetchResponse(status_code=200 if shown.returncode == 0 else 404, text=shown.stdout)

    def publish(self, **overrides):
        params = {
            "work_dir": str(self.work_dir),
            "export_dir": str(self.export_dir),
            "repo_dir": str(self.repo),
            "confirm_public": True,
            "fetch": self.fetch,
            "verify_max_attempts": 1,
            "sleep": lambda _seconds: None,
        }
        return DEFAULT_REGISTRY.execute(
            DEFAULT_REGISTRY.build("publish_pages", **{**params, **overrides}), approved=True
        )

    def public_commits(self) -> list[str]:
        return _git(self.remote, "log", "--format=%H", "gh-pages").splitlines()

    def publication_history(self) -> list[dict]:
        decisions = CanonicalSeasonStore(self.season_root).load(SEASON).decisions
        return (decisions.get("season_lifecycle") or {}).get("publication_history") or []

    def evidence(self) -> dict | None:
        return read_publication_evidence(self.season_root, SEASON, PUBLICATION)


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Workspace:
    # The export pair and its audit have their own gates and tests; the subject here is what follows them.
    monkeypatch.setattr(
        "tournament_scheduler.pipeline.export_parity.gate.publish_parity_gate", lambda **_kwargs: None
    )
    monkeypatch.setattr(
        "tournament_scheduler.pipeline.operator_action._apply_publish_audit_gate", lambda **_kwargs: None
    )
    monkeypatch.setattr(
        "tournament_scheduler.pipeline.pages_publish._parse_owner_repo", lambda _url: ("acme", "hockey")
    )
    return Workspace(tmp_path)


def _disk_full(*_args, **_kwargs):
    raise OSError("disk full")


@pytest.mark.parametrize(
    ("failing_step", "sealed_after_failure"),
    [
        ("tournament_scheduler.pipeline.publication_lifecycle.write_publication_evidence", 1),
        ("tournament_scheduler.publication.export_lifecycle.promote_export_manifest", 0),
    ],
)
def test_rerun_completes_the_publication_without_publishing_again(
    workspace, monkeypatch, failing_step, sealed_after_failure
):
    with monkeypatch.context() as failing:
        failing.setattr(failing_step, _disk_full)
        first = workspace.publish()

    assert first.status == "failed"
    assert any("INCOMPLETE PUBLICATION" in problem for problem in first.problems)
    # The bundle is public although the publication is incomplete, and the result says so.
    assert "verify_status=ok" in first.evidence
    assert "Den offentlige siden viser denne bunten." in first.summary
    assert workspace.evidence() is None
    assert len(workspace.publication_history()) == sealed_after_failure
    public_after_failure = workspace.public_commits()

    second = workspace.publish()

    assert second.status == "ok", (second.summary, second.problems)
    assert workspace.public_commits() == public_after_failure
    assert len(workspace.publication_history()) == 1
    recorded = workspace.evidence()
    assert recorded["publication_evidence"]["pages_commit"] == public_after_failure[0]

    # Once the evidence is on main the publication counts as recorded for the next one.
    _git(workspace.repo, "add", "season")
    _git(workspace.repo, "commit", "-q", "-m", "checkpoint")
    _git(workspace.repo, "push", "-q", "origin", "HEAD:main")
    assert assert_no_unrecorded_publications(repo_dir=str(workspace.repo)) == public_after_failure[0]


def test_unreachable_site_keeps_an_incomplete_publication_failed(workspace, monkeypatch):
    monkeypatch.setattr(publication_lifecycle, "write_publication_evidence", _disk_full)

    result = workspace.publish(fetch=lambda _url: FetchResponse(status_code=0, text="", error="refused"))

    assert result.status == "failed"
    assert "verify_status=warning" in result.evidence
    assert "Den offentlige siden viser denne bunten." not in result.summary


def test_rerun_with_changed_content_publishes_nothing(workspace, monkeypatch):
    with monkeypatch.context() as failing:
        failing.setattr(publication_lifecycle, "write_publication_evidence", _disk_full)
        workspace.publish()
    public_after_failure = workspace.public_commits()
    (workspace.export_dir / "season_plan.html").write_text("<h1>changed</h1>", encoding="utf-8")

    result = workspace.publish()

    assert result.status == "failed"
    assert workspace.public_commits() == public_after_failure
    assert workspace.evidence() is None


def test_another_run_still_waits_for_the_unrecorded_publication(workspace, monkeypatch):
    with monkeypatch.context() as failing:
        failing.setattr(publication_lifecycle, "write_publication_evidence", _disk_full)
        workspace.publish()
    public_after_failure = workspace.public_commits()

    result = workspace.publish(run_id="another-run")

    assert result.status == "blocked"
    assert "not recorded on main" in result.summary
    assert workspace.public_commits() == public_after_failure
