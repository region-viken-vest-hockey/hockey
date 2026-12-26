"""Season ice-time, manual booking assertion, club booking source and protection command handlers."""

from __future__ import annotations

import argparse

from rich.console import Console

_console = Console()


def _cmd_season_set_ice_time_minutes(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season set-ice-time-minutes`` — set ice time minutes for a tournament."""
    from ..application.canonical_season.store_facade import set_ice_time_minutes

    result = set_ice_time_minutes(
        season=args.season,
        tournament_id=args.tournament_id,
        minutes=args.minutes,
        request_id=args.request_id,
        root=args.root,
        actor=args.actor,
        note=args.note,
        reference=args.reference,
        expected_revision=args.expected_revision,
        dry_run=args.dry_run,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _console.print(
            f"[green]✓[/green] Set ice time minutes to {args.minutes} for tournament {args.tournament_id} in season {args.season}"
        )
    return 0


def _cmd_season_clear_ice_time_minutes(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season clear-ice-time-minutes`` — clear ice time minutes for a tournament."""
    from ..application.canonical_season.store_facade import clear_ice_time_minutes

    result = clear_ice_time_minutes(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    elif not result["changed"]:
        _console.print(f"[yellow]○[/yellow] No ice time override is active for tournament {args.tournament_id}")
    else:
        action = "Would clear" if args.dry_run else "Cleared"
        _console.print(
            f"[green]✓[/green] {action} ice time minutes for tournament {args.tournament_id} in season {args.season}"
        )
    return 0


def _cmd_season_ice_time_overrides(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season ice-time-overrides`` — show ice time overrides."""
    from ..application.canonical_season.store_facade import ice_time_override_report

    result = ice_time_override_report(
        season=args.season,
        root=args.root,
        include_released=args.all,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        overrides = result.get("overrides", [])
        if overrides:
            _console.print(f"[green]✓[/green] Ice time overrides for {args.season}:")
            for row in overrides:
                default = f"default {row['default_minutes']}" if row.get("default_minutes") else "no default"
                _console.print(
                    f"  {row.get('tournament_id')} {row.get('age_group')}: {row.get('minutes')} minutes "
                    f"({default}, {row.get('status')})"
                )
        else:
            _console.print(f"[green]✓[/green] No ice time overrides set for season {args.season}")
    return 0


def _cmd_season_change_protections(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season protections`` — list accepted changes that are guarded."""
    from ..application.canonical_season.store_facade import change_protection_report

    result = change_protection_report(
        season=args.season,
        root=args.root,
        include_released=args.all,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        protections = result.get("protections", [])
        if protections:
            _console.print(f"[green]✓[/green] Protections for season {args.season}:")
            for prot in protections:
                team = prot.get("team") or {}
                subject = prot.get("tournament_id") or team.get("label")
                detail = f" = {prot['value']}" if prot.get("value") else ""
                _console.print(
                    f"  {subject} {prot.get('field') or prot.get('kind')}{detail} "
                    f"(request {prot.get('request_id')}, {prot.get('status')})"
                )
        else:
            _console.print(f"[green]✓[/green] No protections set for season {args.season}")
    return 0


def _cmd_season_release_protection(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season release-protection`` — release superseded accepted-change guards."""
    from ..application.canonical_season.store_facade import release_change_protections

    result = release_change_protections(
        season=args.season,
        root=args.root,
        protection_ids=list(args.protection_ids or []) or None,
        request_id=args.request_id,
        actor=args.actor,
        note=args.note,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _console.print(
            f"[green]✓[/green] Released {len(result['released_protection_ids'])} protection(s) in season {args.season}"
        )
    return 0
