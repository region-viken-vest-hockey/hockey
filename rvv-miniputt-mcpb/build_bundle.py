"""Stage disposable MCPB input from canonical sources; never refresh the legacy copy.

This is source staging, not a frozen runtime or proof of host installation.
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import shutil
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(__file__).resolve().parent


def application_files() -> list[Path]:
    """Static import closure, including deferred imports and package initializers."""
    pending = [SOURCE / "src" / "server.py", SOURCE / "src" / "tool_inputs.py"]
    seen: set[Path] = set()
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        relative = path.relative_to(ROOT)
        package = ".".join(relative.parent.parts) if relative.parts[0] == "tournament_scheduler" else ""
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    base = importlib.util.resolve_name("." * node.level + base, package)
                names = [base, *(base + "." + alias.name for alias in node.names)]
            for name in names:
                parts = name.split(".")
                if parts[0] != "tournament_scheduler":
                    continue
                for length in range(1, len(parts) + 1):
                    candidate = ROOT.joinpath(*parts[:length])
                    for module in (candidate.with_suffix(".py"), candidate / "__init__.py"):
                        if module.is_file() and module not in seen:
                            pending.append(module)
    return sorted(p for p in seen if p.is_relative_to(ROOT / "tournament_scheduler"))


def stage(destination: Path) -> Path:
    destination = destination.resolve()
    # Never overwrite any existing directory or stage into tracked source trees.
    if destination.is_relative_to(ROOT) or destination.exists():
        raise ValueError("choose a new disposable directory outside the source checkout")
    destination.mkdir(parents=True)
    for name in ("server.py", "tool_inputs.py"):
        (destination / "src").mkdir(exist_ok=True)
        shutil.copy2(SOURCE / "src" / name, destination / "src" / name)
    for source in application_files():
        target = destination / "src" / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    # Profiles are immutable package data used by canonical preview/inspection.
    shutil.copytree(ROOT / "tournament_scheduler" / "club_profiles",
                    destination / "src" / "tournament_scheduler" / "club_profiles",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (destination / "src" / ".generated-bundle").write_text("canonical source staging\n")
    shutil.copy2(SOURCE / "manifest.json", destination / "manifest.json")
    shutil.copytree(SOURCE / "assets", destination / "assets")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    # Dependency declarations have one owner; no copied requirements/lock refresh.
    (destination / "pyproject.toml").write_text(
        '[project]\nname = "rvv-miniputt-mcp"\nversion = ' + json.dumps(project["version"])
        + '\nrequires-python = ' + json.dumps(project["requires-python"])
        + '\ndependencies = ' + json.dumps(project["dependencies"])
        + '\n\n[tool.uv]\npackage = false\n', encoding="utf-8")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    print(stage(parser.parse_args().destination))
