"""CLI transport for scoped placement exceptions: parse the options, print what is needed."""

from __future__ import annotations

import argparse
import sys
from typing import Any, Mapping

from ..infrastructure.canonical_season_store import SeasonStateError
from ..season.placement_exceptions import PlacementExceptionError, parse_specification


def warn_retired_opt_ins(args: argparse.Namespace) -> None:
    """Say on stderr that a generic opt-in was ignored, so nobody believes it granted anything."""

    if args.allow_manual_placement or args.allow_host_confirmation:
        print(
            "--allow-manual-placement/--allow-host-confirmation authorize nothing on a canonical season; "
            "run the preview and pass back the exact --placement-exception it prints",
            file=sys.stderr,
        )


def placement_exceptions_from_args(args: argparse.Namespace) -> list[dict[str, Any]]:
    """Return the exceptions named on the command line."""

    warn_retired_opt_ins(args)
    try:
        return [
            parse_specification(
                text,
                reason=args.placement_exception_reason or "",
                source=args.placement_exception_source or "",
            )
            for text in args.placement_exceptions or []
        ]
    except PlacementExceptionError as exc:
        raise SeasonStateError(f"Refusing placement exception: {exc}") from exc


def print_required_exceptions(acceptability: Mapping[str, Any] | None) -> None:
    """Print each exception a blocked preview would need, one unwrapped line per placement."""

    for line in required_exception_lines(acceptability):
        print(line)


def required_exception_lines(acceptability: Mapping[str, Any] | None) -> list[str]:
    needed = (acceptability or {}).get("required_placement_exceptions") or []
    if not needed:
        return []
    return [
        "  needs an operator decision for exactly this placement:",
        *(f"    --placement-exception '{item['exception']}'" for item in needed),
        "    --placement-exception-reason '<why>' --placement-exception-source '<who or what confirmed it>'",
    ]


__all__ = ["placement_exceptions_from_args", "print_required_exceptions", "required_exception_lines", "warn_retired_opt_ins"]
