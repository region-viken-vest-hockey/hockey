"""One evaluation snapshot for read-only slot discovery.

Every window, move evaluation and consequence reads this pinned snapshot, never
the store again. The evidence token covers the whole effective evaluation input
(plan, decisions and promoted calendar evidence), not just the canonical
revision, which does not move when calendar evidence is refreshed.
"""

from __future__ import annotations

from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.state import canonical_state_revision


def evidence_token(snapshot) -> dict[str, str]:
    return {
        "canonical_state_revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
        "evaluation_input_sha256": stable_payload_sha256(
            {"schedule": snapshot.schedule, "decisions": snapshot.decisions}
        ),
    }


class PinnedSeasonService:
    """Read-only service view that always returns the snapshot it was pinned to.

    Any other service operation (notably a commit) is deliberately unavailable.
    """

    def __init__(self, snapshot) -> None:
        self._snapshot = snapshot

    def load(self, season: str):
        return self._snapshot


def assert_unchanged(service, season: str, pinned, token: dict[str, str]) -> dict[str, Any]:
    """Refuse a result if the pinned input or the stored input changed during discovery."""

    if evidence_token(pinned) != token:
        raise RuntimeError("Slot discovery changed its pinned snapshot; discovery must never write")
    current = evidence_token(service.load(season))
    if current != token:
        raise SeasonStateError(
            "Canonical state or calendar evidence changed during slot discovery; retry against current state"
        )
    return token
