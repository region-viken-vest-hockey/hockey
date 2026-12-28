"""Structural invariants for the manual software-release workflow (epic #364, issue #622, #984).

These tests parse the workflow statically. They do not run GitHub Actions. They
exist so that the release rules cannot regress silently: manual dispatch only,
a software-specific tag namespace separate from season publication (#549),
publication gated on smoke tests and signing, no secret echo, and minimal
write permissions.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "software-release.yml"
METADATA_SCRIPT = ROOT / "scripts" / "software-release-metadata.py"
MACOS_BUILD_SCRIPT = ROOT / "scripts" / "build-macos-app.sh"
MACOS_PACKAGE_WORKFLOW = ROOT / ".github" / "workflows" / "macos-package.yml"
BUILD_JOBS = ("build-windows", "build-macos-arm64")


def _load_workflow() -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _triggers(data: dict[str, Any]) -> dict[str, Any]:
    # PyYAML applies YAML 1.1 booleans, so `on` may parse as True.
    return data.get("on", data.get(True, {}))


def _run_blocks(job: dict[str, Any]) -> list[str]:
    return [step["run"] for step in job.get("steps", []) if "run" in step]


def _build_text(job: dict[str, Any]) -> str:
    """The job's inline commands plus the shared macOS build script when it calls it."""
    text = "\n".join(_run_blocks(job))
    if "scripts/build-macos-app.sh" in text:
        text += "\n" + MACOS_BUILD_SCRIPT.read_text(encoding="utf-8")
    return text


def _metadata_tag_prefix() -> str:
    spec = importlib.util.spec_from_file_location("software_release_metadata", METADATA_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.SOFTWARE_TAG_PREFIX


def test_workflow_is_manual_dispatch_only():
    data = _load_workflow()
    assert set(_triggers(data)) == {"workflow_dispatch"}


def test_dispatch_inputs_and_mode_choices():
    inputs = _triggers(_load_workflow())["workflow_dispatch"]["inputs"]
    assert {"ref", "mode", "minimum_write_version", "minimum_supported_version", "confirm_publish"} <= set(inputs)
    assert inputs["mode"]["type"] == "choice"
    assert inputs["mode"]["options"] == ["build-only", "publish"]
    assert inputs["mode"]["default"] == "build-only"
    # Floors are maintainer decisions and must be stated explicitly at dispatch.
    assert inputs["minimum_write_version"]["required"] is True
    assert inputs["minimum_supported_version"]["required"] is True


def test_permissions_are_minimal_and_only_publish_can_write_contents():
    data = _load_workflow()
    assert data["permissions"] == {"contents": "read"}
    for name, job in data["jobs"].items():
        permissions = job.get("permissions", data["permissions"])
        if name == "publish":
            assert permissions == {"contents": "write"}
        else:
            assert permissions.get("contents") == "read", name
            assert "write" not in permissions.values(), name


def test_publish_is_gated_on_mode_smoke_and_signing():
    jobs = _load_workflow()["jobs"]
    publish = jobs["publish"]
    assert publish["if"] == "${{ inputs.mode == 'publish' }}"
    assert publish["needs"] == "sign-windows"
    assert publish["environment"] == "software-release"
    # Windows build -> sign-windows
    assert jobs["sign-windows"]["needs"] == "build-windows"
    # Smoke tests run inside each build job
    for build_job in BUILD_JOBS:
        build_steps = [step.get("name", "") for step in jobs[build_job]["steps"]]
        smoke_index = next(i for i, name in enumerate(build_steps) if "smoke-test" in name.lower())
        describe_index = next(i for i, name in enumerate(build_steps) if "Describe the release" in name)
        assert smoke_index < describe_index, f"{build_job}: smoke test must run before describe"


def test_only_the_publish_job_creates_releases_and_publish_requires_confirmation():
    text = WORKFLOW.read_text(encoding="utf-8")
    jobs = _load_workflow()["jobs"]
    for name, job in jobs.items():
        joined = "\n".join(_run_blocks(job))
        if name != "publish":
            assert "gh release" not in joined, name
    publish_run = "\n".join(_run_blocks(jobs["publish"]))
    assert "gh release create" in publish_run
    assert "PUBLISER" in text
    assert text.index("gh release create") < text.index("gh release edit")
    assert "--latest" in publish_run and publish_run.index("--latest") > publish_run.index("gh release create")


def test_software_tag_prefix_is_namespaced_and_matches_metadata_script():
    prefix = _metadata_tag_prefix()
    assert prefix == "rvv-miniputt-app-v"
    assert not prefix.startswith("season")
    assert not re.match(r"^v?\d", prefix)
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "rvv-miniputt-app-v*" in text
    assert "season" not in " ".join(re.findall(r"tag[^\n]*", text)).lower()


def test_signing_key_is_only_an_environment_secret_and_never_echoed():
    data = _load_workflow()
    text = WORKFLOW.read_text(encoding="utf-8")
    sign = data["jobs"]["sign-windows"]
    assert sign["environment"] == "software-release"
    sign_env = next(step["env"] for step in sign["steps"] if step.get("name") == "Sign the Windows manifest")
    assert sign_env["RVV_RELEASE_SIGNING_KEY"] == "${{ secrets.RVV_RELEASE_SIGNING_KEY }}"
    # The secret may only reach a process through env, never through an interpolated run script.
    for job in data["jobs"].values():
        for script in _run_blocks(job):
            assert "secrets." not in script
            assert not re.search(r"echo[^\n]*RVV_RELEASE_SIGNING_KEY", script)
    assert text.count("secrets.RVV_RELEASE_SIGNING_KEY") == 1
    assert "set -x" not in text


def test_macos_builds_are_unsigned_and_never_published():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets.APPLE" not in text
    publish_run = "\n".join(_run_blocks(_load_workflow()["jobs"]["publish"]))
    assert "macos" not in publish_run.lower()


def test_user_inputs_reach_scripts_through_env_not_interpolation():
    for job in _load_workflow()["jobs"].values():
        for step in job.get("steps", []):
            for script in [step.get("run", "")]:
                assert "${{ inputs." not in script, step.get("name")


def test_actions_use_major_version_tags_like_existing_workflows():
    text = WORKFLOW.read_text(encoding="utf-8")
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses
    for ref in uses:
        assert re.match(r"^[\w.-]+/[\w.-]+@v\d+$", ref), ref
    for step_ref in re.findall(r"uses:\s*actions/checkout@\S+", text):
        assert "persist-credentials: false" in text


def test_build_refuses_dirty_or_ambiguous_source():
    for build_job in BUILD_JOBS:
        build_steps = _load_workflow()["jobs"][build_job]["steps"]
        assert any(step.get("run") == "scripts/software-release-source.sh" for step in build_steps), build_job
    source_text = (ROOT / "scripts" / "software-release-source.sh").read_text(encoding="utf-8")
    assert "refs/remotes/origin/" in source_text and "refs/tags/" in source_text
    assert "exactly one branch or tag" in source_text
    assert "source tree is dirty" in source_text
    # Check that each build job checks for dirty tree
    for build_job in BUILD_JOBS:
        build_text = _build_text(_load_workflow()["jobs"][build_job])
        assert "the build modified the source tree" in build_text, build_job
    # Check packaging specs
    windows_text = "\n".join(_run_blocks(_load_workflow()["jobs"]["build-windows"]))
    assert "packaging/windows/rvv-miniputt.spec" in windows_text
    macos_arm64_text = _build_text(_load_workflow()["jobs"]["build-macos-arm64"])
    assert "packaging/macos/rvv-miniputt.spec" in macos_arm64_text
    assert (ROOT / "packaging" / "windows" / "rvv-miniputt.spec").is_file()
    assert (ROOT / "packaging" / "macos" / "rvv-miniputt.spec").is_file()


def test_release_metadata_comes_from_the_built_application_and_is_checked_before_publish():
    for build_job in BUILD_JOBS:
        build_text = _build_text(_load_workflow()["jobs"][build_job])
        # Each build job runs version --json and capabilities --json on its executable
        assert "version --json" in build_text, build_job
        assert "capabilities --json" in build_text, build_job
        assert "software-release-metadata.py describe" in build_text, build_job
    publish_text = "\n".join(_run_blocks(_load_workflow()["jobs"]["publish"]))
    assert "sha256sum -c checksums.txt" in publish_text
    assert "update-manifest.json.sig" in publish_text
    assert "already exists" in publish_text


def test_each_build_names_its_platform_for_the_metadata_script():
    jobs = _load_workflow()["jobs"]
    script_vars = set(re.findall(r'os\.environ\.get\("(RVV_\w+)"', METADATA_SCRIPT.read_text(encoding="utf-8")))
    needed = {"RVV_ARCHIVE_PLATFORM", "RVV_CHANNEL", "RVV_EXECUTABLE_NAME"}
    assert needed <= script_vars
    assert {jobs[name]["env"]["RVV_ARCHIVE_PLATFORM"] for name in BUILD_JOBS} == {"windows-x64", "macos-arm64"}
    for name in BUILD_JOBS:
        assert needed <= set(jobs[name]["env"]), name


def test_macos_build_targets_apple_silicon_through_the_spec():
    spec = (ROOT / "packaging" / "macos" / "rvv-miniputt.spec").read_text(encoding="utf-8")
    assert 'target_arch="arm64"' in spec
    assert 'name="rvv-miniputt.app"' in spec
    # PyInstaller rejects makespec options such as --target-arch next to a spec file.
    assert "--target-arch" not in MACOS_BUILD_SCRIPT.read_text(encoding="utf-8")


def test_macos_smoke_test_runs_without_python_or_git_and_leaves_the_season_unchanged():
    script = MACOS_BUILD_SCRIPT.read_text(encoding="utf-8")
    assert "env -i" in script and "PATH=/nonexistent" in script
    assert "codesign --verify --deep --strict" in script
    assert "season status" in script
    assert "a read-only command changed the season" in script


def test_macos_build_selects_the_archive_of_the_version_just_built():
    # A reused release directory can hold archives of earlier versions.
    script = MACOS_BUILD_SCRIPT.read_text(encoding="utf-8")
    assert 'artifact="$release_dir/rvv-miniputt-$version-macos-arm64.zip"' in script
    assert "rvv-miniputt-*" not in script


def test_macos_package_check_has_no_secrets_or_write_access():
    text = MACOS_PACKAGE_WORKFLOW.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["permissions"] == {"contents": "read"}
    assert "secrets." not in text
    assert "scripts/build-macos-app.sh" in text
    # Both workflows build with the same PyInstaller.
    assert f'pyinstaller=={_load_workflow()["env"]["PYINSTALLER_VERSION"]}' in text
