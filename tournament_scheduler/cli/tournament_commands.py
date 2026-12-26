"""``rvv-miniputt tournament``: list, add, remove or cancel a tournament in the pipeline plan."""

from __future__ import annotations

import argparse
from datetime import date

from rich.console import Console

from .cancel_command import _cmd_cancel
from .pipeline_work import do_re_export, load_plan_and_updater

_console = Console()


def _cmd_tournament(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt tournament`` — tournament management subcommands."""
    handlers = {
        "list": _cmd_tournament_list,
        "add": _cmd_tournament_add,
        "remove": _cmd_tournament_remove,
        "cancel": _cmd_cancel,
    }
    handler = handlers.get(args.t_command)
    if handler is None:
        _console.print("[red]✗[/red] Mangler underkommando (kjør 'rvv-miniputt tournament --help')")
        return 1
    return handler(args)


def _cmd_tournament_list(args: argparse.Namespace) -> int:
    plan, _, _ = load_plan_and_updater(args.work_dir)
    _console.print("[bold]Turneringer i sesongplanen:[/bold]")
    for tournament in plan.tournaments:
        status = ""
        if tournament.cancelled:
            status = f" [red](AVLYST: {tournament.cancellation_reason or 'ingen grunn'})[/red]"
        _console.print(
            f"  [cyan]{tournament.id}[/cyan]  {tournament.date.isoformat()}  {tournament.age_group:5s}  "
            f"{tournament.arena:20s}  {len(tournament.teams)} lag{status}"
        )
    return 0


def _cmd_tournament_add(args: argparse.Namespace) -> int:
    try:
        tournament_date = date.fromisoformat(args.date)
    except ValueError:
        _console.print(f"[red]✗[/red] Ugyldig datoformat '{args.date}'. Bruk YYYY-MM-DD.")
        return 1
    plan, updater, _ = load_plan_and_updater(args.work_dir)
    labels = [label.strip() for label in args.teams.split(",") if label.strip()]
    result = updater.add_tournament(
        plan, args.age_group, labels, tournament_date, args.arena, args.host_club, force=args.force
    )
    return _save(args, plan, updater, result)


def _cmd_tournament_remove(args: argparse.Namespace) -> int:
    plan, updater, _ = load_plan_and_updater(args.work_dir)
    try:
        result = updater.remove_tournament(plan, args.tournament_id)
    except ValueError as exc:
        _console.print(f"[red]✗[/red] {exc}")
        return 1
    return _save(args, plan, updater, result)


def _save(args: argparse.Namespace, plan, updater, result) -> int:
    if not result.success:
        _console.print(f"[red]✗[/red] {result.summary_nb}")
        return 1
    updater.persist_update(plan, result)
    _console.print(f"[green]✓[/green] {result.summary_nb}")
    _console.print("\n[bold]Re-eksporterer...[/bold]")
    return do_re_export(args.work_dir, args.export_dir)
