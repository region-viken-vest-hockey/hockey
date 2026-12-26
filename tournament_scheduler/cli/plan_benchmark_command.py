"""``rvv-miniputt plan benchmark``: compare season plans on the same frozen facts."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping

from rich.console import Console
from rich.markup import escape

from .plan_problem_command import read_planning_problem

_console = Console()


def cmd_plan_benchmark(args: argparse.Namespace) -> int:
    from ..application.planning_benchmark import BenchmarkError

    try:
        return _freeze(args) if args.benchmark_command == "freeze" else _evaluate(args)
    except (BenchmarkError, OSError, ValueError) as exc:
        _console.print(f"[red]✗[/red] {escape(str(exc))}")
        return 1


def _freeze(args: argparse.Namespace) -> int:
    from ..application.planning_benchmark import freeze_benchmark

    built = read_planning_problem(args)
    if built is None:
        return 1
    benchmark = freeze_benchmark(*built, args.output_dir)
    if args.json:
        summary = {key: value for key, value in benchmark.manifest.items() if key != "evaluator_modules"}
        print(json.dumps({**summary, "path": str(benchmark.path)}, indent=2, ensure_ascii=False))
    else:
        _console.print(f"[green]✓[/green] Sammenligningsgrunnlag {benchmark.benchmark_id} ligger i {benchmark.path}")
    return 0


def _evaluate(args: argparse.Namespace) -> int:
    from ..application.planning_benchmark import evaluate_benchmark, load_benchmark

    result = evaluate_benchmark(load_benchmark(args.benchmark), _read(args.candidate),
                                _read(args.reference) if args.reference else None)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        _print(result)
    return 0 if result["candidate"]["ok"] else 1


def _read(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} inneholder ikke en sesongplan")
    return value


def _print(result: Mapping[str, Any]) -> None:
    evaluator = result["evaluator"]
    if not evaluator["same_as_frozen"]:
        _console.print(f"[yellow]Reglene er endret siden grunnlaget ble laget "
                       f"({len(evaluator['changed_modules'])} moduler). Resultatet kan ikke sammenlignes med eldre.[/yellow]")
    for key, name in (("candidate", "Planen"), ("reference", "Referansen")):
        if (judged := result.get(key)) is None:
            continue
        broken = ", ".join(f"{code} ({count})" for code, count in judged["violations"].items())
        _console.print(f"{name}: {'består alle harde krav' if judged['ok'] else 'bryter harde krav: ' + broken}")
    comparison = result.get("comparison")
    if comparison is None:
        return
    _console.print(f"Like turneringer: {comparison['identical_tournaments']} av {comparison['candidate_tournaments']}")
    for metric in comparison["metrics"]:
        if metric["delta"]:
            verdict = "[red]dårligere[/red]" if metric["regressed"] else "[green]bedre[/green]"
            _console.print(f"  {metric['metric']}: {metric['old']:g} mot {metric['new']:g}, {verdict}")
