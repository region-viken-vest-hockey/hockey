"""Cancelled-tournament notices shown inside the active season timeline."""

from __future__ import annotations

import json
from typing import Any

from .script_json import script_json

# Identity, place, time and teams only. The cancellation reason and booking
# evidence stay on the dedicated cancelled page.
_NOTICE_FIELDS = ("id", "d", "a", "g", "h", "p", "ts", "te")


def cancelled_notices_json(cancelled_tournaments_json: str) -> str:
    """Reduce the cancelled page's payload to the timeline notice payload."""
    entries: list[dict[str, Any]] = json.loads(cancelled_tournaments_json)
    return script_json([{key: entry[key] for key in _NOTICE_FIELDS if key in entry} for entry in entries])
