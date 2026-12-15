"""CLI transport for ``season add-registered-team`` (parse and render only)."""

from __future__ import annotations

import argparse
import json
import sys

from rich.console import Console

_console = Console()


def add_registered_team_parser(season_sub: argparse._SubParsersAction) -> None:
    p = season_sub.add_parser(
        "add-registered-team",
        help="Add one late-registered team to the canonical registered pool without replanning",
    )
    p.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    p.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    p.add_argument("--club", required=True, help="Club (validated against the club registry)")
    p.add_argument("--team", dest="label", required=True, help="Team label")
    p.add_argument("--age-group", required=True, help="Age group, e.g. U9")
    p.add_argument("--effective-from", required=True, help="Effective date YYYY-MM-DD recorded as provenance")
    p.add_argument("--request-id", required=True, help="Stable request id recorded in history")
    p.add_argument(
        "--registration-input",
        default="inputs/registrations/registered-teams.csv",
        help="Authoritative registration CSV the team must appear in",
    )
    p.add_argument("--expected-revision", default=None, help="Canonical revision reviewed in the dry-run (required for --apply)")
    p.add_argument(
        "--expected-registration-fingerprint",
        default=None,
        help="registration_input_fingerprint reviewed in the dry-run (required for --apply)",
    )
    p.add_argument("--actor", default=None, help="Operator identity")
    p.add_argument("--note", default="", help="Reason recorded in decision history")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Preview only; writes nothing")
    mode.add_argument("--apply", action="store_true", help="Commit against --expected-revision")
    p.add_argument("--json", action="store_true", help="Print the result as JSON")


def _cmd_season_add_registered_team(args: argparse.Namespace) -> int:
    from ..application.canonical_season_service import CanonicalSeasonService

    result = CanonicalSeasonService(root=args.root).add_registered_team(
        season=args.season,
        club=args.club,
        label=args.label,
        age_group=args.age_group,
        effective_from=args.effective_from,
        request_id=args.request_id,
        registration_input=args.registration_input,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
        expected_revision=args.expected_revision,
        expected_registration_fingerprint=args.expected_registration_fingerprint,
    )
    unverified = result.get("status") == "applied" and result.get("reload_verified") is not True
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    elif not unverified:
        _console.print(f"[green]✓[/green] {result['status']}: {result['team']['club']}/{result['team']['age_group']}/{result['team']['label']}")
    if unverified:
        print(
            "error: the team addition was committed but the post-commit reload did not verify it "
            "(reload_verified=false); inspect the canonical season state before any further mutation",
            file=sys.stderr,
        )
        return 1
    return 0
