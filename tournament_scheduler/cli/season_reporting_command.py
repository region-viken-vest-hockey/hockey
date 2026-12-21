"""Read-only season history, inspection, placement, decision-ledger and guest-slot report handlers."""

from __future__ import annotations

import argparse

from rich.console import Console

_console = Console()


def _cmd_season_history(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season history`` — show season history."""
    from ..application.canonical_season.store_facade import history_inventory

    result = history_inventory(
        season=args.season,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        entries = result.get("entries", [])
        if entries:
            _console.print(f"[green]✓[/green] History for season {args.season}:")
            for entry in entries:
                _console.print(f"  {entry.get('timestamp')}: {entry.get('description')}")
        else:
            _console.print(f"[green]✓[/green] No history entries for season {args.season}")
    return 0


def _cmd_season_compact_history(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season compact-history`` — show compact season history."""
    from ..application.canonical_season.store_facade import compact_history

    result = compact_history(
        season=args.season,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        entries = result.get("entries", [])
        if entries:
            _console.print(f"[green]✓[/green] Compact history for season {args.season}:")
            for entry in entries:
                _console.print(f"  {entry.get('timestamp')}: {entry.get('description')}")
        else:
            _console.print(f"[green]✓[/green] No compact history entries for season {args.season}")
    return 0


def _cmd_season_tourney_inspection(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season tourney-inspection`` — inspect tournament details."""
    from ..application.canonical_season.store_facade import tournament_inspection

    result = tournament_inspection(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if result:
            _console.print(f"[green]✓[/green] Inspection for tournament {args.tournament_id} in season {args.season}:")
            for key, value in result.items():
                _console.print(f"  {key}: {value}")
        else:
            _console.print(f"[yellow]⚠[/yellow] No inspection data found for tournament {args.tournament_id}")
    return 0


def _cmd_season_placement_infeasibility(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season placement-infeasibility`` — show placement infeasibility details."""
    from ..application.canonical_season.store_facade import placement_infeasibility_report

    result = placement_infeasibility_report(
        season=args.season,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if result:
            _console.print(f"[green]✓[/green] Placement infeasibility report for season {args.season}:")
            for key, value in result.items():
                _console.print(f"  {key}: {value}")
        else:
            _console.print(f"[yellow]⚠[/yellow] No placement infeasibility data for season {args.season}")
    return 0


def _cmd_season_decision_ledger(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season decision-ledger`` — show decision ledger."""
    from ..application.canonical_season.store_facade import change_request_ledger

    result = change_request_ledger(
        season=args.season,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        entries = result.get("entries", [])
        if entries:
            _console.print(f"[green]✓[/green] Decision ledger for season {args.season}:")
            for entry in entries:
                _console.print(f"  {entry.get('timestamp')}: {entry.get('description')}")
        else:
            _console.print(f"[green]✓[/green] No decision ledger entries for season {args.season}")
    return 0


def _cmd_season_guest_slot_report(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season guest-slot-report`` — show guest slot report."""
    from ..application.canonical_season.store_facade import guest_slot_report

    result = guest_slot_report(
        season=args.season,
        root=args.root,
    )
    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        report = result.get("report", {})
        if report:
            _console.print(f"[green]✓[/green] Guest slot report for season {args.season}:")
            for key, value in report.items():
                _console.print(f"  {key}: {value}")
        else:
            _console.print(f"[yellow]⚠[/yellow] No guest slot data for season {args.season}")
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
