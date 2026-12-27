"""Read-only ``rvv-miniputt season export-diff`` command handler.

Transport only: argument handling, rendering and exit codes. Comparison
semantics live in ``publication.export_diff``.
"""

from __future__ import annotations

import argparse
import json as _json
import subprocess
import sys
from pathlib import Path

from rich.console import Console

_console = Console()
EXIT_REFUSED = 2
EXIT_FAIL_ON = 1


def _read_pages_pointer(pages_ref: str, root: str) -> dict | None:
    """Read ``latest/_season_meta.json`` from *pages_ref* without any network fetch."""
    repo_dir = Path(root).resolve()
    while repo_dir != repo_dir.parent and not (repo_dir / ".git").exists():
        repo_dir = repo_dir.parent
    if not (repo_dir / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "show", f"{pages_ref}:latest/_season_meta.json"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return _json.loads(proc.stdout)
    except (ValueError, TypeError):
        return None


def _cmd_season_export_diff(args: argparse.Namespace) -> int:
    from ..publication.export_diff import (
        ExportDiffError,
        build_export_diff,
        fail_on_triggered,
        render_json,
        render_table,
    )
    from ..publication.export_diff.artifacts import SAMPLE_LIMIT
    from ..publication.export_lifecycle import publication_history_root

    season_root = Path(args.root)
    export_root = Path(args.export_root) if args.export_root else publication_history_root(season_root)

    pages_ref: str | None = getattr(args, "pages_ref", None)

    def _pages_pointer() -> dict | None:
        if not pages_ref:
            return None
        return _read_pages_pointer(pages_ref, args.root)

    try:
        report = build_export_diff(
            season=args.season,
            from_ref=args.from_ref,
            to_ref=args.to_ref,
            export_root=export_root,
            pages_season_pointer=_pages_pointer,
            sample_limit=None if args.all_differences else SAMPLE_LIMIT,
        )
    except ExportDiffError as exc:
        _console.print(f"[red]✗[/red] {exc}", markup=True, highlight=False)
        return EXIT_REFUSED
    text = render_json(report) if args.json else render_table(report, differences=args.all_differences)
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()
    return EXIT_FAIL_ON if fail_on_triggered(report, args.fail_on) else 0
