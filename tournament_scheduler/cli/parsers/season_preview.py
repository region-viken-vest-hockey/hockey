"""Parser for the read-only ``season preview`` consequence command."""

from __future__ import annotations

import argparse

from .as_of import add_as_of
from .common import add_placement_exception_flags, add_regression_acceptance_flags, add_reviewed_consequence_flag
from .season_extra_tournaments import add_extra_tournament_parser


def add_season_preview_parser(season_sub: argparse._SubParsersAction) -> None:
    season_preview = season_sub.add_parser(
        "preview",
        help="Read-only consequence preview for one scoped canonical operation (replace, swap, move, remove, batch or repair)",
    )
    season_preview.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    season_preview.add_argument(
        "--operation",
        required=True,
        choices=["replace", "swap", "move", "remove", "batch", "repair"],
        help="Scoped canonical operation to preview",
    )
    season_preview.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    season_preview.add_argument("--work-dir", default=".pipeline", help="Pipeline work directory for verification context")
    season_preview.add_argument(
        "--expected-revision",
        default=None,
        help="Canonical revision the preview was reviewed against; a different current revision is reported as stale",
    )
    season_preview.add_argument("--tournament-id", default=None, help="Durable tournament id (replace, move)")
    season_preview.add_argument("--tournament-ids", nargs="+", default=None, help="Durable tournament ids (remove)")
    season_preview.add_argument("--remove-team", default=None, help="Participant label to remove (replace, remove)")
    season_preview.add_argument("--add-team", default=None, help="Participant label to add (replace)")
    season_preview.add_argument("--tournament-a-id", default=None, help="First tournament id (swap)")
    season_preview.add_argument("--team-a", default=None, help="Participant label in the first tournament (swap)")
    season_preview.add_argument("--tournament-b-id", default=None, help="Second tournament id (swap)")
    season_preview.add_argument("--team-b", default=None, help="Participant label in the second tournament (swap)")
    season_preview.add_argument("--date", default=None, help="Candidate date (move)")
    season_preview.add_argument("--arena", default=None, help="Candidate arena (move)")
    season_preview.add_argument("--host-club", default=None, help="Candidate host club (move)")
    season_preview.add_argument("--start-time", default=None, help="Candidate start time (move)")
    season_preview.add_argument("--allow-cross-half", action="store_true", help="Allow a move across the Christmas boundary (move)")
    season_preview.add_argument("--option-id", default=None, help="Repair option id from season repair-options (repair)")
    season_preview.add_argument("--finding", default=None, help="Finding id the repair option resolves (repair, optional)")
    add_placement_exception_flags(season_preview)
    add_regression_acceptance_flags(season_preview)
    add_reviewed_consequence_flag(season_preview)
    add_as_of(season_preview, "tournaments before it are played and a repair never changes them (repair)")
    season_preview.add_argument(
        "--reconcile-withdrawal",
        action="store_true",
        help="Reconcile the withdrawal for a genuine season/age-group withdrawal (remove)",
    )
    season_preview.add_argument(
        "--operations-file",
        default=None,
        help="Scenario JSON file for a batch preview (same format as season batch --operations)",
    )
    season_preview.add_argument(
        "--scope",
        action="append",
        default=None,
        help="Affected tournament id for a batch preview (repeatable, comma-separated accepted)",
    )
    season_preview.add_argument("--actor", default=None, help="Operator identity")
    season_preview.add_argument("--note", default="", help="Reason recorded with the previewed operation")
    season_preview.add_argument("--request-id", default=None, help="Stable source/request id for the previewed operation")
    season_preview.add_argument(
        "--fail-on-blocked",
        action="store_true",
        help="Return exit code 3 unless the preview verdict is safe_to_apply",
    )
    season_preview.add_argument("--json", action="store_true", help="Print the normalized preview as JSON")

    season_swap = season_sub.add_parser(
        "swap-candidates",
        help="Read-only, unranked participant-swap discovery over a bounded tournament scope (never writes)",
    )
    season_swap.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    season_swap.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    season_swap.add_argument(
        "--tournament-ids",
        nargs="+",
        required=True,
        help="Scoped tournament ids, 2 to 10; only same-age pairs inside this scope are evaluated",
    )
    season_swap.add_argument("--json", action="store_true", help="Print the discovery result as JSON")

    season_move_candidates = season_sub.add_parser(
        "move-candidates",
        help="Read-only, unranked same-host free-ice move discovery over a bounded tournament scope (never writes)",
    )
    season_move_candidates.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    season_move_candidates.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    season_move_candidates.add_argument(
        "--tournament-ids",
        nargs="+",
        required=True,
        help="Scoped tournament ids, 1 to 10; each is moved only to verified free ice on its own host",
    )
    add_as_of(season_move_candidates, "days before it are played and never proposed")
    season_move_candidates.add_argument("--json", action="store_true", help="Print the discovery result as JSON")

    shortages = season_sub.add_parser(
        "shortage-candidates",
        help="Read-only search for rule-checked roster changes that give teams the tournaments they are missing (never writes)",
    )
    shortages.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    shortages.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    shortages.add_argument("--club", default=None, help="Only shortages of this club")
    shortages.add_argument("--age-group", default=None, help="Only shortages in this age group")
    shortages.add_argument("--after", default=None, metavar="YYYY-MM-DD", help="Only change tournaments after this date (default: today)")
    shortages.add_argument("--skip-tournament-ids", nargs="+", default=[], help="Tournaments that must stay as they are")
    shortages.add_argument("--max-changes", type=int, default=10, help="Most changes in one proposal (default: 10)")
    shortages.add_argument("--json", action="store_true", help="Print the full result as JSON")

    add_extra_tournament_parser(season_sub)

    slots = season_sub.add_parser("slot-candidates", help="Read-only ranked slots and all rejected calendar windows with rule failures")
    slots.add_argument("--season", required=True)
    slots.add_argument("--root", default="season")
    slots.add_argument("--tournament-id", required=True)
    slots.add_argument("--host", action="append", default=[], metavar="CLUB=ARENA", help="Additional host and arena (repeatable); original host always included")
    slots.add_argument("--window-start", default="08:00", help="Daily search horizon start, not arena opening hours")
    slots.add_argument("--window-end", default="20:00", help="Daily search horizon end (same day)")
    slots.add_argument("--allow-cross-half", action="store_true", help="Evaluate with the explicit planning-half exception (apply needs the same flag)")
    add_as_of(slots, "days before it are played and never evaluated")
    slots.add_argument("--json", action="store_true")
