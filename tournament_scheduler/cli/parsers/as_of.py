"""The shared ``--as-of`` reference day of commands that only ask about the future."""

from __future__ import annotations

import argparse
from datetime import date


def iso_date(value: str) -> str:
    """Accept only a real ``YYYY-MM-DD`` day, so a typo never disables the cutoff."""

    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def add_as_of(parser: argparse.ArgumentParser, effect: str) -> None:
    parser.add_argument(
        "--as-of", type=iso_date, default=None, help=f"YYYY-MM-DD reference day; {effect} (default: today)"
    )
