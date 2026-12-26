from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_types.py"


@pytest.fixture
def guard(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("check_types", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("# header\npkg/old.py\t2\n", encoding="utf-8")
    monkeypatch.setattr(module, "BASELINE_PATH", baseline)

    def check(errors: dict[str, int], *argv: str) -> int:
        found = {path: [f"{n}: problem" for n in range(count)] for path, count in errors.items()}
        monkeypatch.setattr(module, "run_pyright", lambda: found)
        return module.main(list(argv))

    return module, baseline, check


def test_recorded_errors_pass_and_new_ones_fail(guard) -> None:
    _module, _baseline, check = guard
    assert check({"pkg/old.py": 2}) == 0
    assert check({"pkg/old.py": 1}) == 0
    assert check({"pkg/old.py": 3}) == 1
    assert check({"pkg/old.py": 2, "pkg/new.py": 1}) == 1


def test_lowering_the_baseline_never_raises_it(guard) -> None:
    _module, baseline, check = guard
    assert check({"pkg/old.py": 3, "pkg/new.py": 1}, "--lower-baseline") == 1
    assert baseline.read_text(encoding="utf-8") == "# header\npkg/old.py\t2\n"
    assert check({"pkg/old.py": 1}, "--lower-baseline") == 0
    assert baseline.read_text(encoding="utf-8") == "# header\npkg/old.py\t1\n"
    assert check({}, "--lower-baseline") == 0
    assert baseline.read_text(encoding="utf-8") == "# header\n"


def test_a_check_that_could_not_run_is_a_failure(guard, monkeypatch) -> None:
    module, _baseline, _check = guard

    def unavailable() -> dict[str, list[str]]:
        raise RuntimeError("no report")

    monkeypatch.setattr(module, "run_pyright", unavailable)
    assert module.main([]) == 2
