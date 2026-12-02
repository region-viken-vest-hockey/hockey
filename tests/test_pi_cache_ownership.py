"""Hermetic Git evidence for the canonical Pi ownership guard's cache boundary."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests import test_skill_ownership as ownership


def git(root: Path, *args: str):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def commit(root: Path):
    git(root, "-c", "user.name=Ownership Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "Fixture state")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    prompts = root / ".pi/prompts"
    prompts.mkdir(parents=True)
    for name in ("implement-issue.md", "rvv-miniputt-operate.md"):
        (prompts / name).write_text("# Transport fixture\n")
    (root / ".pi/settings.json").write_text(json.dumps({
        "packages": ["git:github.com/niclas-lindgren/orca-orchestrator"]}))
    (root / ".gitignore").write_text(".pi/git/\n")
    git(root, "add", ".")
    commit(root)
    cache = root / ".pi/git/vendor/package"
    cache.mkdir(parents=True)
    (cache / "extension.ts").write_text("export const externalPackage = true;\n")
    monkeypatch.setattr(ownership, "REPO_ROOT", root)
    monkeypatch.setattr(ownership, "PI_PROMPTS_DIR", prompts)
    return root


def assert_refused():
    with pytest.raises(AssertionError):
        ownership.test_pi_has_no_rvv_implementation_or_configuration_beyond_prompts()


def test_ignored_untracked_external_install_is_allowed(repo):
    git(repo, "check-ignore", "--quiet", ".pi/git/")
    assert git(repo, "ls-files", "--", ".pi/git").stdout == b""
    ownership.test_pi_has_no_rvv_implementation_or_configuration_beyond_prompts()


def test_untracked_cache_not_positively_ignored_is_refused(repo):
    (repo / ".gitignore").write_text("")
    assert_refused()


@pytest.mark.parametrize("index_state", ["staged", "committed", "staged-deletion", "intent-to-add"])
def test_repository_owned_cache_implementation_is_refused(repo, index_state):
    path = ".pi/git/vendor/package/extension.ts"
    if index_state == "intent-to-add":
        git(repo, "add", "-N", "-f", path)
    else:
        git(repo, "add", "-f", path)
        if index_state != "staged":
            commit(repo)
        if index_state == "staged-deletion":
            git(repo, "rm", "--cached", path)
    assert_refused()


@pytest.mark.parametrize("name", ["extensions", "cache", "git-extra", "operator.py", "config.json"])
def test_ignored_arbitrary_pi_resources_are_still_refused(repo, name):
    path = repo / ".pi" / name
    path.write_text("unexpected repository behavior\n")
    with (repo / ".gitignore").open("a") as ignore:
        ignore.write(f".pi/{name}\n")
    git(repo, "check-ignore", "--quiet", str(path))
    assert_refused()


@pytest.mark.parametrize("uncertainty", ["missing-index", "corrupt-index", "index-lock",
                                         "dangling-index-lock", "symlink-index", "unborn-head"])
def test_uncertain_git_index_state_fails_closed(repo, uncertainty):
    index = Path(git(repo, "rev-parse", "--git-path", "index").stdout.decode().strip())
    if not index.is_absolute():
        index = repo / index
    if uncertainty == "missing-index":
        index.unlink()
    elif uncertainty == "corrupt-index":
        index.write_bytes(b"not a Git index")
    elif uncertainty == "index-lock":
        index.with_name(index.name + ".lock").write_bytes(b"writer in progress")
    elif uncertainty == "dangling-index-lock":
        index.with_name(index.name + ".lock").symlink_to("missing-lock-target")
    elif uncertainty == "symlink-index":
        original = index.with_name("fixture-index")
        index.rename(original)
        index.symlink_to(original)
    else:
        git(repo, "symbolic-ref", "HEAD", "refs/heads/unborn-fixture")
    assert_refused()


@pytest.mark.parametrize("failure", ["missing-git", "ignore-query-error"])
def test_git_command_uncertainty_fails_closed(repo, monkeypatch, failure):
    run = subprocess.run
    def fail(command, *args, **kwargs):
        if failure == "missing-git":
            raise FileNotFoundError("Git unavailable")
        if "check-ignore" in command:
            raise subprocess.CalledProcessError(128, command)
        return run(command, *args, **kwargs)
    monkeypatch.setattr(subprocess, "run", fail)
    assert_refused()


@pytest.mark.parametrize("variable", ["GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"])
def test_ambient_git_state_override_is_not_trusted(repo, monkeypatch, variable):
    monkeypatch.setenv(variable, str(repo / "alternate-state"))
    assert_refused()


@pytest.mark.parametrize("change", ["index", "head"])
def test_changing_git_state_during_classification_fails_closed(repo, monkeypatch, change):
    run = subprocess.run
    changed = []
    def mutate(command, *args, **kwargs):
        result = run(command, *args, **kwargs)
        if "check-ignore" in command and not changed:
            changed.append(True)
            if change == "index":
                (repo / "marker.txt").write_text("index changed during observation\n")
                run(["git", "-C", str(repo), "add", "marker.txt"], check=True, capture_output=True)
            else:
                run(["git", "-C", str(repo), "symbolic-ref", "HEAD", "refs/heads/changed-fixture"],
                    check=True, capture_output=True)
        return result
    monkeypatch.setattr(subprocess, "run", mutate)
    assert_refused()
    assert changed


@pytest.mark.parametrize("resource", ["extra-prompt", "settings"])
def test_cache_exemption_does_not_bypass_existing_prompt_or_settings_checks(repo, resource):
    if resource == "extra-prompt":
        (repo / ".pi/prompts/extra.md").write_text("unexpected command\n")
    else:
        (repo / ".pi/settings.json").write_text(json.dumps({"packages": ["unexpected-package"]}))
    assert_refused()


def test_non_repository_state_fails_closed(repo):
    (repo / ".git").rename(repo / ".fixture-git-not-active")
    assert_refused()


def test_symlink_named_like_the_cache_is_not_trusted(repo, tmp_path):
    # Replace only the disposable fixture cache, never the installed harness.
    import shutil
    shutil.rmtree(repo / ".pi/git")
    external = tmp_path / "external"
    external.mkdir()
    (repo / ".pi/git").symlink_to(external, target_is_directory=True)
    assert_refused()
