"""``rvv-miniputt plan problem``: the normalized planning problem from the Stage 1/2 checkpoints."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any

from rich.console import Console

_console = Console()


def read_planning_problem(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The problem and the Stage 1/2 evidence it was built from; ``None`` after telling what is missing."""
    from ..pipeline.state import PipelineState, StageName
    from ..planning.contract import build_planning_problem
    from ..season.waivers import load_active_waivers

    state = PipelineState(args.work_dir)
    config = state.read_stage(StageName.CONFIG)
    if not config:
        _console.print("[red]✗[/red] Fant ingen Stage 1-konfigurasjon i arbeidsmappen. Kjør Stage 1 først.")
        return None
    scraping_result = state.read_stage(StageName.SCRAPING)

    planned = (state.read_stage(StageName.PLANNING) or {}).get("plan", {})
    start, end = args.start_date or planned.get("start_date"), args.end_date or planned.get("end_date")
    if not start or not end:
        _console.print(
            "[red]✗[/red] Kunne ikke bestemme planleggingsvinduet — oppgi --start-date/--end-date "
            "eller kjør Stage 3 først."
        )
        return None

    waivers = load_active_waivers(state.work_dir)
    problem = build_planning_problem(
        config, scraping_result, date.fromisoformat(start), date.fromisoformat(end), waivers=waivers)
    return problem, {"config": config, "scraping": scraping_result, "waivers": waivers}


def cmd_plan_problem(args: argparse.Namespace) -> int:
    built = read_planning_problem(args)
    if built is None:
        return 1
    payload = json.dumps(built[0], indent=2, ensure_ascii=False)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(payload)
        _console.print(f"[green]✓[/green] Skrev planning_problem.json til {args.output}")
    else:
        print(payload)
    return 0
