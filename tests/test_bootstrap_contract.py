"""Static/bootstrap contract tests for one-command developer setup."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts" / "bootstrap"
CHECK = ROOT / "scripts" / "check"
README = ROOT / "README.md"


def test_bootstrap_script_is_valid_shell_and_pins_ci_python():
    result = subprocess.run(
        ["sh", "-n", str(BOOTSTRAP)],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert result.returncode == 0, result.stderr

    text = BOOTSTRAP.read_text(encoding="utf-8")
    assert "PYTHON_VERSION=${PYTHON_VERSION:-3.12}" in text
    assert "UV_VERSION=${UV_VERSION:-0.12.17}" in text
    assert 'uv/$UV_VERSION/install.sh' in text
    assert 'venv --seed --python "$PYTHON_VERSION"' in text
    assert 'INSTALL_PLAYWRIGHT=${INSTALL_PLAYWRIGHT:-1}' in text
    assert '"$ROOT_DIR/scripts/check" dependency-lock lint quick secret-scan' in text
    assert "mise install gitleaks" in text


def test_dependency_lock_uses_selected_repository_python():
    text = CHECK.read_text(encoding="utf-8")
    assert 'RVV_CHECK_PYTHON="$PYTHON_CMD"' in text
    assert '"$RVV_CHECK_PYTHON" -m venv "$tmp_dir"' in text
    assert "python3 -m venv" not in text


def test_mise_pins_the_repository_python_and_gate_refuses_a_mismatched_interpreter():
    mise = (ROOT / "mise.toml").read_text(encoding="utf-8")
    assert 'python = "3.12"' in mise

    check = CHECK.read_text(encoding="utf-8")
    assert "command -v python3.12" in check
    assert "was compiled with Python" in check
    assert "Run make bootstrap" in check


def test_gate_fails_fast_with_make_sync_hint_when_interpreter_lacks_tooling(tmp_path):
    check = CHECK.read_text(encoding="utf-8")
    assert "require_tooling()" in check
    assert "dependency-lock|secret-scan|tracked-paths) ;;" in check

    # Run a copy in a directory without ./venv, as in a fresh agent worktree.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy2(CHECK, scripts / "check")
    result = subprocess.run(
        [str(scripts / "check"), "lint"],
        cwd=tmp_path,
        env={**os.environ, "PYTHON": "/bin/false"},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert result.returncode == 2
    assert "missing project tooling" in result.stderr
    assert "make sync" in result.stderr
    assert "==> Ruff lint" not in result.stdout


def test_readme_documents_single_bootstrap_command():
    text = README.read_text(encoding="utf-8")
    assert "make bootstrap" in text
    assert "Python 3.12" in text
    assert "scripts/bootstrap" in text


def test_rules_report_honors_selected_repository_python():
    rules = (ROOT / "scripts" / "rules-report.sh").read_text(encoding="utf-8")
    check = CHECK.read_text(encoding="utf-8")
    assert 'PYTHON_CMD=${PYTHON:-python3}' in rules
    assert '"$PYTHON_CMD" -m pytest' in rules
    assert 'env PYTHON="$PYTHON_CMD" sh scripts/rules-report.sh' in check
