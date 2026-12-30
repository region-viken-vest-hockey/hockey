"""Only the command layer writes to stdout or ends the process.

A command's stdout is its result, and ``--json`` callers parse it. Code below ``cli/`` returns
typed results or raises, and reports progress on stderr. Its own ``main()`` entry points are exempt.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.source_trees import parsed_source

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tournament_scheduler"

#: Presentation or process-control modules outside ``cli/``. Shrink this list; do not extend it.
ALLOWED = {
    "local_api/launcher.py": "announces the URL of the server it starts",
    "tools/calendar_compare.py": "standalone diagnostic tool",
    "utils/rich_output.py": "console helper used by the command layer",
}


def _is_stderr(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "stderr"


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((item.value for item in call.keywords if item.arg == name), None)


def _violation(node: ast.AST) -> str | None:
    if isinstance(node, ast.Raise):
        raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        if isinstance(raised, ast.Name) and raised.id == "SystemExit":
            return "raises SystemExit"
    if not isinstance(node, ast.Call):
        return None
    name = ast.unparse(node.func)
    if name == "print" and not _is_stderr(_keyword(node, "file")):
        return "prints to stdout"
    if name.endswith("Console"):
        stderr = _keyword(node, "stderr")
        if not (isinstance(stderr, ast.Constant) and stderr.value is True):
            return "opens a stdout console"
    if name == "sys.stdout.write":
        return "prints to stdout"
    if name == "sys.exit":
        return "calls sys.exit"
    return None


def _is_entry_point(node: ast.AST) -> bool:
    if isinstance(node, ast.FunctionDef):
        return node.name == "main"
    return isinstance(node, ast.If) and "__name__" in ast.unparse(node.test)


def boundary_violations(tree: ast.Module) -> list[str]:
    found: list[str] = []

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if _is_entry_point(child):
                continue
            problem = _violation(child)
            if problem:
                found.append(f"{getattr(child, 'lineno', 0)}: {problem}")
            visit(child)

    visit(tree)
    return found


def _violations_by_module() -> dict[str, list[str]]:
    result = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative.startswith("cli/") or path.name == "__main__.py":
            continue
        found = boundary_violations(parsed_source(path))
        if found:
            result[relative] = found
    return result


def test_lower_layers_do_not_write_stdout_or_exit() -> None:
    violations = _violations_by_module()
    unexpected = {name: found for name, found in violations.items() if name not in ALLOWED}
    assert not unexpected, f"return a typed result or use report_progress: {unexpected}"
    stale = sorted(set(ALLOWED) - set(violations))
    assert not stale, f"no longer needed in ALLOWED: {stale}"


def test_scan_finds_each_kind_of_violation() -> None:
    source = (
        "def f():\n"
        "    print('a')\n"
        "    print('b', file=sys.stderr)\n"
        "    Console()\n"
        "    Console(stderr=True)\n"
        "    sys.exit(1)\n"
        "    raise SystemExit(2)\n"
        "def main():\n"
        "    print('c')\n"
    )
    assert [item.split(":")[0] for item in boundary_violations(ast.parse(source))] == ["2", "4", "6", "7"]


def test_progress_goes_to_stderr(capsys) -> None:
    from tournament_scheduler.utils.progress import report_progress

    report_progress("[plan] halvveis")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "[plan] halvveis\n"
