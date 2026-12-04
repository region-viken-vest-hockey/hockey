"""Missing Git is not a successful optional probe or publication operation."""
from __future__ import annotations

import pytest

from tournament_scheduler.pipeline import pages_publish as pages
from tournament_scheduler.pipeline.pages_publication_list import list_publication_history


@pytest.fixture
def no_git(monkeypatch):
    def missing(*a, **kw):
        raise FileNotFoundError("git")
    monkeypatch.setattr(pages.subprocess, "run", missing)
    monkeypatch.setattr(pages.shutil, "which", lambda name: None)


def test_missing_git_never_returns_success(no_git, tmp_path):
    with pytest.raises(pages.PagesPublishError, match="installert"):
        pages._git(["status"], cwd=str(tmp_path))
    for probe in (pages._branch_exists_locally, pages._commit_ref_exists):
        with pytest.raises(pages.PagesPublishError):
            probe(str(tmp_path), "main")
    with pytest.raises(pages.PagesPublishError):
        pages._branch_exists_on_remote(str(tmp_path), "origin", "gh-pages")
    bundle = tmp_path / "export"
    bundle.mkdir()
    (bundle / "index.html").write_text("safe")
    result = pages.publish(export_dir=str(bundle), run_id="run", repo_dir=str(tmp_path))
    assert str(getattr(result.status, "value", result.status)) != "ok"
    assert not (tmp_path / ".git").exists()
    assert list_publication_history(repo_dir=str(tmp_path)) == []


def test_missing_working_directory_is_distinct(monkeypatch, tmp_path):
    monkeypatch.setattr(pages.shutil, "which", lambda name: "/usr/bin/git")
    with pytest.raises(FileNotFoundError):
        pages._git(["status"], cwd=str(tmp_path / "absent"))


def test_cwd_is_validated_independently_of_git_presence(monkeypatch, tmp_path):
    from tournament_scheduler.pipeline import pages_git

    calls = []
    monkeypatch.setattr(pages_git.subprocess, "run", lambda *a, **k: calls.append(a))
    for installed in (True, False):
        monkeypatch.setattr(pages.shutil, "which", lambda name, installed=installed: "/usr/bin/git" if installed else None)
        with pytest.raises(FileNotFoundError, match="does not exist"):
            pages._git(["status"], cwd=str(tmp_path / "absent"))
        afile = tmp_path / "file"
        afile.write_text("x")
        with pytest.raises(NotADirectoryError):
            pages._git(["status"], cwd=str(afile))
    assert calls == []


def test_every_pages_git_caller_uses_the_single_checked_owner():
    import inspect
    from tournament_scheduler.pipeline import pages_publish, pages_snapshot, pages_publication_list

    for module in (pages_publish, pages_snapshot, pages_publication_list):
        assert "subprocess.run([\"git\"" not in inspect.getsource(module).replace("'", '"').replace("subprocess.run(\n", "subprocess.run(")
    assert pages_publish._git.__module__.endswith("pages_git")
