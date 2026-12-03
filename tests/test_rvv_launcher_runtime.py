"""The launcher must use the dependency-provisioned runtime, not a mise shim."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("command", [("status",), ("stage3", "reset", "--help")])
def test_setup_python_runtime_beats_unprovisioned_mise_shims(tmp_path, command):
    script = tmp_path / "scripts" / "rvv-miniputt"
    script.parent.mkdir()
    shutil.copy2(ROOT / "scripts" / "rvv-miniputt", script)
    shims = tmp_path / "shims"
    for name in ("python3", "python3.12"):
        _executable(shims / name, 'echo "unprovisioned mise Python" >&2; exit 1')
    runtime = tmp_path / "setup-python"
    _executable(runtime / "bin" / "python3", 'printf "setup-python %s\\n" "$*"')
    env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}", "pythonLocation": str(runtime)}
    env.pop("PYTHON", None)
    result = subprocess.run([str(script), *command], cwd=tmp_path, env=env,
                            text=True, capture_output=True, check=True)
    assert result.stdout.startswith("setup-python -m tournament_scheduler.cli.")
    assert "unprovisioned" not in result.stderr
    if command == ("status",):
        assert "rvv_cli status" in result.stdout
    else:
        assert "stage3_reset_command --help" in result.stdout


def test_explicit_python_and_repository_venv_keep_precedence(tmp_path):
    script = tmp_path / "scripts" / "rvv-miniputt"
    script.parent.mkdir()
    shutil.copy2(ROOT / "scripts" / "rvv-miniputt", script)
    explicit = _executable(tmp_path / "explicit-python", 'echo explicit-python')
    env = {**os.environ, "PYTHON": str(explicit), "pythonLocation": str(tmp_path / "missing")}
    result = subprocess.run([str(script), "status"], cwd=tmp_path, env=env,
                            text=True, capture_output=True, check=True)
    assert result.stdout.strip() == "explicit-python"
    _executable(tmp_path / "venv" / "bin" / "python3", 'echo repository-venv')
    result = subprocess.run([str(script), "status"], cwd=tmp_path, env=env,
                            text=True, capture_output=True, check=True)
    assert result.stdout.strip() == "repository-venv"
