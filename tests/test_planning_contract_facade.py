"""The planning contract is a surface without logic, and its three parts stay independent."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tournament_scheduler.planning import contract

PLANNING = Path(contract.__file__).parent


def _imports(name: str) -> set[str]:
    tree = ast.parse((PLANNING / f"{name}.py").read_text(encoding="utf-8"))
    return {node.module.rsplit(".", 1)[-1] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def test_the_contract_only_names_what_its_parts_offer():
    tree = ast.parse((PLANNING / "contract.py").read_text(encoding="utf-8"))
    assert not [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))]
    assert all(hasattr(contract, name) for name in contract.__all__)


@pytest.mark.parametrize(("part", "others"), [
    ("problem_builder", {"candidate_verification", "candidate_scoring"}),
    ("candidate_verification", {"problem_builder", "candidate_scoring", "opponent_scoring"}),
    ("candidate_scoring", {"problem_builder", "candidate_verification", "candidate_tournament_checks"}),
])
def test_building_checking_and_scoring_do_not_depend_on_each_other(part, others):
    assert not _imports(part) & (others | {"contract"})


def test_no_part_imports_the_surface():
    parts = [path.stem for path in PLANNING.glob("candidate_*.py")] + ["calendar_windows", "calendar_interpretations"]
    assert len(parts) > 8
    assert not [part for part in parts if "contract" in _imports(part)]
