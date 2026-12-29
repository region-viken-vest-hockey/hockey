"""
Canonical season maintenance command handlers for the RVV Miniputt CLI.

Transport only: each handler parses argparse input, delegates to the
``tournament_scheduler.application.canonical_season.store_facade`` facade, and renders the result. Domain
verdicts, validation and persistence live in the canonical season application
services; ``SeasonStateError`` raised there is handled by ``_cmd_season``.
"""

from __future__ import annotations

import argparse
import json as _json
from datetime import date
from typing import Any

from rich.console import Console

_console = Console()


def _emit_json(result: Any) -> None:
    print(_json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


def _dry_run_label(args: argparse.Namespace) -> str:
    return "Preview" if getattr(args, "dry_run", False) else "Applied"


def _split_regression_acceptances(raw: list[str] | None) -> list[str] | None:
    return list(raw) if raw else None


def _verification_problem(args: argparse.Namespace) -> dict | None:
    """Canonical planning problem used by mutation gates (same contract as approve)."""
    from .verification_problem import _canonical_verification_problem

    return _canonical_verification_problem(args.work_dir, args.season, args.root)


def _cmd_season_move(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season move`` — move one tournament to a new date/arena/host/time."""
    from ..application.canonical_season.moved_start_times import start_time_lines, start_times_released_since
    from ..application.canonical_season.store_facade import move_tournament
    from ..infrastructure.canonical_season_store import load_decisions
    from .placement_exception_input import placement_exceptions_from_args
    from .season_move_dry_run import print_move_dry_run_summary

    if args.dry_run and not args.verbose:
        return print_move_dry_run_summary(args, problem=_verification_problem(args))
    before = load_decisions(args.season, root=args.root)
    result = move_tournament(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
        date=args.date,
        arena=args.arena,
        host_club=args.host_club,
        start_time=args.start_time,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        problem=_verification_problem(args),
        allow_cross_half=args.allow_cross_half,
        request_id=args.request_id,
        placement_exceptions=placement_exceptions_from_args(args),
        expected_revision=args.expected_revision,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(
            f"[green]✓[/green] {_dry_run_label(args)} move of {args.tournament_id} for {args.season}"
        )
        if not args.dry_run:
            for line in start_time_lines(start_times_released_since(before, load_decisions(args.season, root=args.root))):
                print(line)
    return 0


def _cmd_season_replace_participant(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season replace-participant``."""
    from ..application.canonical_season.removal_approval import describe_removed
    from ..application.canonical_season.store_facade import replace_participant

    result = replace_participant(
        season=args.season,
        tournament_id=args.tournament_id,
        remove_team_label=args.remove_team,
        add_team_label=args.add_team,
        problem=_verification_problem(args),
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        request_id=args.request_id,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(
            f"[green]✓[/green] {_dry_run_label(args)} replacement in {args.tournament_id}: "
            f"{args.remove_team} -> {args.add_team}"
        )
        if (replacement := result.get("replacement") or {}).get("approval_required"):
            _console.print(f"  {describe_removed(replacement['teams_removed'])}. --note must say who approved it.")
    blocked = (result.get("verdict") or {}).get("status") == "blocked"
    if args.dry_run and args.fail_on_blocked and blocked:
        return 3
    return 0


def _cmd_season_remove_participant(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season remove-participant``."""
    from ..application.canonical_season.store_facade import remove_participant

    result = remove_participant(
        season=args.season,
        tournament_ids=list(args.tournament_ids or []),
        remove_team_label=args.remove_team,
        reconcile_withdrawal=args.reconcile_withdrawal,
        problem=_verification_problem(args),
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        request_id=args.request_id,
        accept_regressions=_split_regression_acceptances(args.accept_team_regressions),
        accept_regression_reason=args.accept_regression_reason,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(
            f"[green]✓[/green] {_dry_run_label(args)} removal of {args.remove_team} for {args.season}"
        )
    return 0


def _cmd_season_withdrawal_report(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season withdrawals`` — read-only withdrawal ledger."""
    from ..application.canonical_season.store_facade import withdrawal_report

    result = withdrawal_report(args.season, root=args.root, include_released=args.all)
    _emit_json(result)
    return 0


def _cmd_season_release_withdrawal(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season release-withdrawal``."""
    from ..application.canonical_season.store_facade import release_participation_withdrawals

    result = release_participation_withdrawals(
        season=args.season,
        root=args.root,
        withdrawal_ids=list(args.withdrawal_ids or []) or None,
        request_id=args.request_id,
        actor=args.actor,
        note=args.note,
        restore_participants=args.restore_participant,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] Released participation withdrawals for {args.season}")
    return 0


def _cmd_season_rename_teams(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season rename-team`` — rename canonical team identities."""
    from ..application.canonical_season.store_facade import rename_teams

    mappings: list[dict[str, str]] = []
    for raw in args.mapping or []:
        parts = [part.strip() for part in raw.split(",")]
        if len(parts) != 4:
            _console.print(
                f"[red]✗[/red] Invalid --mapping {raw!r}: expected club,age_group,from_label,to_label"
            )
            return 1
        club, age_group, from_label, to_label = parts
        mappings.append({"club": club, "age_group": age_group, "from_label": from_label, "to_label": to_label})

    club_values = args.club or []
    age_values = args.age_group or []
    from_values = args.from_label or []
    to_values = args.to_label or []
    if not (len(club_values) == len(age_values) == len(from_values) == len(to_values)):
        if club_values or age_values or from_values or to_values:
            _console.print("[red]✗[/red] --club, --age-group, --from and --to must be given the same number of times")
            return 1
    for club, age_group, from_label, to_label in zip(club_values, age_values, from_values, to_values):
        mappings.append({"club": club, "age_group": age_group, "from_label": from_label, "to_label": to_label})

    result = rename_teams(
        season=args.season,
        mappings=mappings,
        problem=_verification_problem(args),
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        request_id=args.request_id,
        input_path=None if args.no_input_update else args.input,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} team rename for {args.season}")
    return 0


def _cmd_season_changes(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season changes`` — request-grouped change ledger (optionally written)."""
    from ..application.canonical_season.changes import render_change_log_markdown, write_change_log_markdown
    from ..application.canonical_season.store_facade import change_request_ledger

    ledger = change_request_ledger(args.season, root=args.root)
    path = write_change_log_markdown(ledger, root=args.root) if args.write else None
    if args.json:
        payload = dict(ledger)
        if path:
            payload["markdown_path"] = str(path)
        _emit_json(payload)
    elif args.markdown:
        print(render_change_log_markdown(ledger))
    else:
        _console.print(f"[green]✓[/green] Change ledger for {args.season}")
        if path:
            _console.print(f"  Wrote {path}")
    return 0


def _cmd_season_approvals(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season approvals`` — read-only approval/lock status."""
    from ..application.canonical_season.store_facade import approval_report

    _emit_json(approval_report(args.season, root=args.root))
    return 0


def _cmd_season_constraints(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season constraints`` — read-only request constraint report."""
    from ..application.canonical_season.store_facade import request_constraint_report

    _emit_json(request_constraint_report(args.season, root=args.root, include_released=args.all))
    return 0


def _cmd_season_add_constraint(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season add-constraint``."""
    from ..application.canonical_season.store_facade import add_request_constraint

    teams: list[dict[str, str]] = []
    if args.team_club or args.team_label:
        teams.append({"club": args.team_club, "label": args.team_label, "age_group": args.team_age_group})
    if args.team2_club or args.team2_label:
        teams.append({"club": args.team2_club, "label": args.team2_label, "age_group": args.team2_age_group})

    result = add_request_constraint(
        season=args.season,
        type=args.type,
        request_id=args.request_id,
        teams=teams or None,
        date_from=args.date_from,
        date_to=args.date_to,
        min_days=args.min_days,
        root=args.root,
        actor=args.actor,
        note=args.note,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] Recorded {args.type} constraint for {args.season}")
    return 0


def _cmd_season_release_constraint(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season release-constraint``."""
    from ..application.canonical_season.store_facade import release_request_constraints

    result = release_request_constraints(
        season=args.season,
        root=args.root,
        constraint_ids=list(args.constraint_ids or []) or None,
        request_id=args.request_id,
        actor=args.actor,
        note=args.note,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] Released request constraints for {args.season}")
    return 0


def _cmd_season_booking_set(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-set`` — record a manual booking assertion."""
    from ..application.canonical_season.store_facade import set_manual_booking_assertion

    result = set_manual_booking_assertion(
        season=args.season,
        tournament_id=args.tournament_id,
        booking_status=args.status,
        root=args.root,
        actor=args.actor,
        note=args.note,
        reference=args.reference or "",
        source_scope=args.source_scope or "tournament",
        source_assertion_id=args.source_assertion_id,
        stated_date=args.stated_date,
        stated_start=args.stated_start,
        stated_end=args.stated_end,
        expected_revision=args.expected_revision,
        supersede=args.supersede,
        dry_run=args.dry_run, pin=args.pin, pin_reason=args.pin_reason,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(
            f"[green]✓[/green] {_dry_run_label(args)} booking status {args.status} for {args.tournament_id}"
        )
    return 0


def _cmd_season_booking_clear(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-clear``."""
    from ..application.canonical_season.store_facade import clear_manual_booking_assertion

    result = clear_manual_booking_assertion(
        season=args.season,
        tournament_id=args.tournament_id,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} booking clear for {args.tournament_id}")
    return 0


def _cmd_season_booking_source_set(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-source-set``."""
    from ..application.canonical_season.store_facade import set_club_booking_source

    result = set_club_booking_source(
        season=args.season,
        club=args.club,
        source_document=args.source_document,
        source_version=args.source_version,
        root=args.root,
        actor=args.actor,
        note=args.note,
        reference=args.reference or "",
        source_fingerprint=args.source_fingerprint,
        expected_revision=args.expected_revision,
        dry_run=args.dry_run,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} booking source for {args.club}")
    return 0


def _cmd_season_booking_sources(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-sources`` — read-only club booking sources."""
    from ..application.canonical_season.store_facade import club_booking_sources

    _emit_json(club_booking_sources(season=args.season, club=args.club, root=args.root))
    return 0


def _cmd_season_confirm_calendar_booking(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season confirm-calendar-booking``."""
    from ..application.canonical_season.store_facade import confirm_calendar_booking

    result = confirm_calendar_booking(
        season=args.season,
        event_fingerprint=args.event_fingerprint,
        tournament_id=args.tournament_id,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        supersede_manual_assertion_id=args.supersede_manual_assertion,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} calendar booking confirmation for {args.tournament_id}")
        lock = result["participants_lock"]
        if lock["previously_locked"] and not lock["locked"]:
            _console.print(f"[yellow]⚠[/yellow] Participants lock not carried over ({lock['reason']}). Review the roster, then lock it again with season approve --participants-lock")
    return 0


def _cmd_season_release_calendar_booking(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season release-calendar-booking``."""
    from ..application.canonical_season.store_facade import release_calendar_booking

    result = release_calendar_booking(
        season=args.season,
        event_fingerprint=args.event_fingerprint,
        tournament_id=args.tournament_id,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} calendar booking release")
    return 0


def _cmd_season_booking_status(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-status`` — read-only booking status."""
    from .booking_status_text import print_booking_status

    print_booking_status(args)
    return 0


def _cmd_season_calendar_booking_candidates(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season calendar-booking-candidates`` — read-only candidates."""
    from ..application.canonical_season.store_facade import calendar_booking_candidates

    _emit_json(calendar_booking_candidates(season=args.season, club=args.club, root=args.root))
    return 0


def _cmd_season_calendar_booking_findings(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season calendar-booking-findings`` — read-only findings."""
    from ..application.canonical_season.store_facade import calendar_booking_findings

    _emit_json(calendar_booking_findings(season=args.season, root=args.root, as_of=args.as_of or date.today()))
    return 0


def _cmd_season_booking_assessment(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season booking-assessment`` — read-only calendar booking assessment."""
    from ..application.canonical_season.store_facade import calendar_booking_assessment
    from ..booking.assessment_export import normalize_booking_reconciliation

    # Past tournaments are not booking work: CLI supplies the day (#1042).
    assessment = calendar_booking_assessment(
        season=args.season, club=args.club, root=args.root, date_window_days=args.date_window_days,
        as_of=args.as_of or date.today(),
    )
    # The raw matrix repeats every event for every tournament of its club.
    _emit_json(normalize_booking_reconciliation(assessment))
    return 0


def _cmd_season_reconcile_calendars(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season reconcile-calendar-bookings``."""
    from ..application.canonical_season.store_facade import reconcile_calendar_bookings

    result = reconcile_calendar_bookings(
        season=args.season,
        club=args.club,
        root=args.root,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
    )
    if args.json:
        _emit_json(result)
    else:
        _console.print(f"[green]✓[/green] {_dry_run_label(args)} calendar reconciliation for {args.club}")
    return 0
