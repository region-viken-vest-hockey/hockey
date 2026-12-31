"""What ``scripts/check quick`` leaves out still runs on every code PR."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts/check").read_text(encoding="utf-8")
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
OWNERS = {"OPERATOR_TESTS": "operator", "REPRODUCIBILITY_TESTS": "reproducibility", "PORTABILITY_TESTS": "portability"}


def _phase(name: str) -> str:
    return re.search(rf"^    {name}\)\n(.*?)^      ;;", CHECK, re.M | re.S).group(1)


def test_quick_ignores_only_files_that_another_phase_runs():
    owned = re.search(r"local owned=\((.*)\)", _phase("quick")).group(1)
    assert re.findall(r"\$\{(\w+)\[@\]\}", owned) == list(OWNERS)
    assert _phase("quick").count("--ignore") == 1
    default_phases = re.search(r"run_all\(\) \{\n  local phases=\((.*)\)", CHECK).group(1).split()
    for array, phase in OWNERS.items():
        assert f'"${{{array}[@]}}"' in _phase(phase)
        assert phase in default_phases
        assert re.search(rf"run: scripts/check {phase}$", CI, re.M)
        files = re.search(rf"^{array}=\((.*?)\)", CHECK, re.M | re.S).group(1).split()
        assert files and all((ROOT / file).is_file() for file in files)
