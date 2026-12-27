"""The teams that take the places a retiring team leaves, as suggested and as accepted."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError


@dataclass
class RebalanceProposal:
    """A candidate team to fill a vacancy in an affected away tournament."""

    tournament_id: str
    vacancy_host_club: str
    candidate_club: str
    candidate_label: str
    candidate_age_group: str
    reason: str
    # Metrics for comparing alternatives
    fairness_before: Mapping[str, float] = field(default_factory=dict)
    fairness_after: Mapping[str, float] = field(default_factory=dict)
    spacing_ok: bool = True
    travel_impact: float = 0.0
    respects_locks: bool = True
    respects_protections: bool = True


def refuse_unrelated_proposals(proposals: Sequence[RebalanceProposal], tournament_ids: Iterable[str]) -> None:
    """A misspelled tournament must not quietly leave its place empty."""
    unrelated = sorted({p.tournament_id for p in proposals} - set(tournament_ids))
    if unrelated:
        raise SeasonStateError(f"The team does not leave these proposed tournaments: {', '.join(unrelated)}")


def as_proposals(items: Sequence[Any] | None) -> list[RebalanceProposal]:
    """Read proposals from a reviewed JSON file, or keep the ones already built."""
    return [
        item
        if isinstance(item, RebalanceProposal)
        else RebalanceProposal(
            tournament_id=item["tournament_id"],
            vacancy_host_club=item["vacancy_host_club"],
            candidate_club=item["candidate_club"],
            candidate_label=item["candidate_label"],
            candidate_age_group=item["candidate_age_group"],
            reason=item.get("reason", "retirement_vacancy_rebalance"),
        )
        for item in items or []
    ]


def proposal_dict(proposal: RebalanceProposal) -> dict[str, str]:
    return {
        "tournament_id": proposal.tournament_id,
        "vacancy_host_club": proposal.vacancy_host_club,
        "candidate_club": proposal.candidate_club,
        "candidate_label": proposal.candidate_label,
        "candidate_age_group": proposal.candidate_age_group,
        "reason": proposal.reason,
    }


__all__ = ["RebalanceProposal", "as_proposals", "proposal_dict", "refuse_unrelated_proposals"]
