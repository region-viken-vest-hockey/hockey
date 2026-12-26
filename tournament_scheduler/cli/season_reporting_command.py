"""Read-only season history, inspection, placement, decision-ledger and guest-slot report handlers."""

from __future__ import annotations

import argparse

from rich.console import Console

_console = Console()


def _cmd_season_compact_history(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season compact-history``. Nothing is written without ``--apply``."""
    from ..application.canonical_season.store_facade import compact_history

    result = compact_history(
        season=args.season,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run or not args.apply,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        action = "Would compact" if result["dry_run"] else "Compacted"
        _console.print(
            f"[green]✓[/green] {action} {result['compacted_moves']} of {result['history_events']} history events "
            f"for season {args.season}, saving {result['chars_saved']} characters"
        )
        if result["dry_run"] and result["compacted_moves"]:
            _console.print("  Nothing was written. Run again with --apply to compact.")
    return 0


def _cmd_season_inspect_tournament(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season inspect tournament`` — inspect tournament details."""
    from ..application.canonical_season.store_facade import tournament_inspection

    result = tournament_inspection(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
        include_released_constraints=getattr(args, 'all', False),
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if result:
            from .booking_status_text import _row_lines

            _console.print(f"[green]✓[/green] Inspection for tournament {args.tournament_id} in season {args.season}:")
            for key, value in result.items():
                if key == "booking" and isinstance(value, dict):
                    # Keep the existing complete inspection/provenance contract;
                    # the readable source/attention lines are additive.
                    _console.print(f"  {key}: {value}", markup=False)
                    for line in _row_lines(value):
                        _console.print(line, markup=False)
                else:
                    _console.print(f"  {key}: {value}")
        else:
            _console.print(f"[yellow]⚠[/yellow] No inspection data found for tournament {args.tournament_id}")
    return 0


def _cmd_season_inspect_constraints(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season inspect constraints`` — inspect request constraints."""
    from ..application.canonical_season.store_facade import constraint_inspection

    result = constraint_inspection(
        season=args.season,
        team=args.team,
        tournament_id=args.tournament_id,
        date=args.date,
        include_released=getattr(args, 'all', False),
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if result:
            _console.print(f"[green]✓[/green] Constraint inspection for season {args.season}:")
            for key, value in result.items():
                _console.print(f"  {key}: {value}")
        else:
            _console.print(f"[yellow]⚠[/yellow] No constraint data found for season {args.season}")
    return 0


def _cmd_season_inspect_candidates(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season inspect candidates`` — list replacement candidates."""
    from ..application.canonical_season.store_facade import replacement_candidates

    result = replacement_candidates(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
        replace_team_label=getattr(args, 'replace_team', None),
        eligible_clubs=getattr(args, 'eligible_clubs', None),
        eligible_team_labels=getattr(args, 'eligible_team_labels', None),
        legal_only=getattr(args, 'legal_only', False),
        limit=getattr(args, 'limit', None),
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if isinstance(result, list):
            _console.print(f"[green]✓[/green] Found {len(result)} replacement candidates for tournament {args.tournament_id} in season {args.season}:")
            for i, candidate in enumerate(result, 1):
                _console.print(f"  {i}. {candidate}")
        elif result:
            _console.print(f"[green]✓[/green] Ranked replacement candidates for tournament {args.tournament_id} in season {args.season}:")
            best = result.get("best_candidate")
            if best:
                _console.print(
                    f"  Best: {best['remove_team']['label']} → {best['add_team']['label']} "
                    f"({best['add_team']['club']}): {best['ranking_reason']}"
                )
            for candidate in result.get("candidates") or []:
                verdict = "safe" if candidate.get("safe_to_apply") else "blocked"
                _console.print(
                    f"  {candidate['rank']}. {candidate['remove_team']['label']} → "
                    f"{candidate['add_team']['label']} ({candidate['add_team']['club']}) "
                    f"[{verdict}] {candidate['ranking_reason']}"
                )
            if result.get("booking_evidence", {}).get("provisional"):
                _console.print("  [yellow]Booking coverage is incomplete; fairness ranking is provisional.[/yellow]")
            _console.print("  Read-only search; apply separately with season replace-participant and --request-id.")
        else:
            _console.print(f"[yellow]⚠[/yellow] No replacement candidates found for tournament {args.tournament_id} in season {args.season}")
    return 0


def _cmd_season_inspect_slots(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season inspect slots`` -- rank tournaments for one team."""
    from ..application.canonical_season_service import CanonicalSeasonService

    result = CanonicalSeasonService(root=args.root).team_slot_candidates(
        season=args.season,
        team_label=args.team,
        club=args.club,
        today=args.from_date,
        legal_only=args.legal_only,
        limit=args.limit,
    )
    if args.json:
        import json as _json

        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    team = result["team"]
    _console.print(
        f"[green]✓[/green] {result['candidate_count']} slot(s) for {team['label']} ({team['club']}, {team['age_group']}) "
        f"from {result['considered_from']}; plays {result['team_participations']}, target {result['team_target']}"
    )
    for item in result["candidates"]:
        verdict = "safe" if item["verdict"].get("applicable") else "blocked: " + ", ".join(item["verdict"].get("blockers") or [])
        displaced = item["displaced_team"]
        _console.print(
            f"  {item['rank']}. {item['tournament_id']} {item['date']} displaces {displaced['label']} "
            f"({displaced['club']}, surplus {item['displaced_surplus']:+d}) [{verdict}]"
        )
    for vacancy in result["vacancies"]:
        _console.print(f"  vacancy: {vacancy['tournament_id']} {vacancy['date']} has {vacancy['open_places']} open place(s)")
    _console.print("  Read-only; apply several with 'season batch' replace_participant operations.")
    return 0


def _cmd_season_inspect(args: argparse.Namespace) -> int:
    """Dispatch ``rvv-miniputt season inspect <tournament|constraints|candidates>``."""
    handlers = {
        "tournament": _cmd_season_inspect_tournament,
        "constraints": _cmd_season_inspect_constraints,
        "candidates": _cmd_season_inspect_candidates,
        "slots": _cmd_season_inspect_slots,
    }
    handler = handlers.get(args.inspect_command)
    if handler is None:
        _console.print("[red]✗[/red] Missing inspect subcommand")
        return 1
    return handler(args)
