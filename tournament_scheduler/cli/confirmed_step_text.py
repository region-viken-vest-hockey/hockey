"""Lines that every command with a preview and a confirmation code prints in the same way."""

from __future__ import annotations

from typing import Any, Mapping


def also_worse_lines(result: Mapping[str, Any]) -> list[str]:
    """What else gets worse for the teams, besides their number of tournaments."""

    if not result["also_worse"]:
        return []
    return ["  This also gets worse for them:", *(f"    {row['team']}: {row['text']}" for row in result["also_worse"])]


__all__ = ["also_worse_lines"]
