"""Which code judges a candidate: the verifier, the scorer and the rules they import.

Two results are only comparable when the same rules judged them. The identity is a hash per module
of the static import closure, so it needs no Git and names the modules that differ. The closure
stays inside the packages that hold planning rules. Late imports also lead to reports, storage and
the pipeline, and a change there does not make two results incomparable.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Iterator, Mapping

PACKAGE = "tournament_scheduler"
#: ``verify_candidate``/``score_candidate`` and the comparison of their results.
ENTRY_MODULES = (f"{PACKAGE}.planning.contract", f"{PACKAGE}.scoring.quality_objectives")
RULE_PACKAGES = frozenset({
    "booking", "clubs", "hosting", "models", "models_calendar", "participation", "placement", "planning", "repair",
    "rules", "scoring", "season", "serialization", "shape", "utils",
})
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def _source(module: str, root: Path) -> Path | None:
    parts = module.split(".")[1:]
    base = root.joinpath(*parts)
    return next((path for path in (base / "__init__.py", base.with_suffix(".py")) if path.is_file()), None)


def _imports(module: str, path: Path, text: str) -> Iterator[str]:
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(package[: len(package) - node.level + 1]) if node.level else ""
            name = ".".join(part for part in (base, node.module) if part)
            yield name
            yield from (f"{name}.{alias.name}" for alias in node.names)  # a submodule, when one exists


def evaluator_modules(root: Path = _PACKAGE_ROOT) -> dict[str, str]:
    """The hash of each module that can take part in a judgement, also when it is imported late."""
    found: dict[str, str] = {}
    pending: list[str] = list(ENTRY_MODULES)
    while pending:
        module = pending.pop()
        parts = module.split(".")
        if module in found or parts[0] != PACKAGE or len(parts) < 2 or parts[1] not in RULE_PACKAGES:
            continue
        path = _source(module, root)
        if path is None:  # a name imported from a module, not a module itself
            continue
        text = path.read_text(encoding="utf-8")
        found[module] = hashlib.sha256(text.encode()).hexdigest()
        pending.extend(_imports(module, path, text))
        pending.extend(".".join(parts[:depth]) for depth in range(2, len(parts)))
    return dict(sorted(found.items()))


def evaluator_fingerprint(modules: Mapping[str, str]) -> str:
    return hashlib.sha256("\n".join(f"{name} {digest}" for name, digest in sorted(modules.items())).encode()).hexdigest()


def changed_modules(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
