"""A directory of CSV files as the season input, for a region without ``input.xlsx``.

The files and their columns belong to ``LocalBundleAdapter``. This turns its result into the
Stage 1 config, and refuses facts that Stage 1 would otherwise drop without a word.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.season_input import SeasonInputError
from tournament_scheduler.planning.config_contract import KNOWN_CONFIG_FIELDS


class SeasonDirectoryError(ValueError):
    """The directory cannot be used as the season input."""


def load_directory_config(path: str | Path) -> dict[str, Any]:
    # The adapters read workbooks through this package, so they are imported when needed.
    from tournament_scheduler.input_adapters import LocalBundleAdapter, to_legacy_config

    try:
        season = LocalBundleAdapter(path, actor="operator").read()
    except SeasonInputError as exc:
        lines = "\n".join(f"{found.location}: {found.message}" for found in exc.diagnostics)
        raise SeasonDirectoryError(f"The season files in '{path}' cannot be used:\n{lines}") from exc
    if season.operator_allocations or season.operator_assertions:
        raise SeasonDirectoryError(
            f"allocations.csv and bookings.csv in '{path}' are not used when planning. "
            "Enter ice times with 'sources set-ice-time' and remove the files."
        )
    unknown = sorted(set(season.rules) - KNOWN_CONFIG_FIELDS)
    if unknown:
        raise SeasonDirectoryError(f"settings.csv in '{path}' has unknown settings: {', '.join(unknown)}")
    return to_legacy_config(season)
