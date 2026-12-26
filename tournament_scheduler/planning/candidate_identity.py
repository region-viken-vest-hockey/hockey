"""What a candidate, a tournament date and a team are to every reader of the contract."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

CANDIDATE_SCHEMA_VERSION = 1


TeamIdentity = Tuple[str, str, str]


def candidate_from_plan_dict(
    plan_dict: Dict[str, Any],
    *,
    source: str = "SeasonPlanner",
    planner_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Wrap a canonical ``SeasonPlanCodec.to_dict`` payload in the stable candidate envelope."""
    candidate = dict(plan_dict)
    candidate["schema_version"] = CANDIDATE_SCHEMA_VERSION
    candidate["source"] = {"planner": source, "version": planner_version}
    return candidate


def extract_candidate(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return the candidate payload from *data*, whatever shape it was loaded in.

    Accepts a raw candidate dict (top-level ``"tournaments"`` key), a Stage 3
    pipeline checkpoint payload (``{"plan": {...}, "rules_report": ...}``),
    or a full checkpoint file envelope (``{"stage": ..., "data": {"plan":
    ...}}`` as written by ``PipelineState.write_stage``). Always returns a
    dict with a ``"schema_version"`` set so downstream code doesn't need to
    special-case older, unversioned checkpoints.
    """
    if "tournaments" not in data and isinstance(data.get("data"), dict):
        data = data["data"]
    if "tournaments" in data:
        candidate = dict(data)
    elif isinstance(data.get("plan"), dict):
        candidate = dict(data["plan"])
    else:
        raise ValueError("Could not find a candidate plan (expected a 'tournaments' or 'plan' key)")
    candidate.setdefault("schema_version", CANDIDATE_SCHEMA_VERSION)
    return candidate


def candidate_content_fingerprint(candidate: Mapping[str, Any]) -> str:
    """Canonical content fingerprint for one candidate envelope.

    Candidate identity is a lifecycle contract shared by the Stage 3 session
    and every repair/arena provider, so it has exactly one implementation
    here. The schema default is applied before hashing so an unversioned
    legacy checkpoint and the same candidate after ``extract_candidate``
    hashes to one identity rather than two. Callers must hash the same
    candidate body shape (the payload ``extract_candidate`` returns), never a
    wrapper and a body interchangeably.
    """
    normalized = dict(candidate)
    normalized.setdefault("schema_version", CANDIDATE_SCHEMA_VERSION)
    payload = json.dumps(normalized, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_date(value: Any) -> Optional[date]:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _team_identity(team: Mapping[str, Any]) -> TeamIdentity:
    """Return a (club, label, age_group) identity for *team*.

    Team labels (e.g. "Ringerike 1") are only unique *within* an age group's
    roster — the same label is routinely reused across age groups (and
    occasionally across clubs), so any cross-tournament bookkeeping (season
    participation counts, per-team dates, opponent-pair history) must key on
    the full triple, not the label alone, or unrelated teams that happen to
    share a label get merged together. See `team_key()` in `models.py` for
    the same disambiguation applied to display strings.
    """
    return (team.get("club", ""), team.get("label", ""), team.get("age_group", ""))


def _display_label(identity: TeamIdentity, duplicate_labels: "set[str]") -> str:
    club, label, age_group = identity
    if label in duplicate_labels:
        return f"{label} ({club}, {age_group})"
    return label


def _duplicate_labels(tournaments: Iterable[Dict[str, Any]]) -> "set[str]":
    seen: Dict[str, set[TeamIdentity]] = {}
    for t in tournaments:
        for team in t.get("teams", []):
            identity = _team_identity(team)
            seen.setdefault(identity[1], set()).add(identity)
    return {label for label, identities in seen.items() if len(identities) > 1}


def _participation_search_evidence(
    problem: Optional[Mapping[str, Any]],
) -> Optional[Mapping[TeamIdentity, Any]]:
    """Return the per-team search/acceptance evidence carried by *problem*.

    Canonical season maintenance injects persisted operator acceptances here so
    the same independent verifier that classifies every other deviation also
    honours an explicit ``operator_accepted`` decision. The field is optional:
    an ordinary planner problem carries no acceptances and keeps the exact
    previous classification behaviour.
    """
    if not isinstance(problem, Mapping):
        return None
    evidence = problem.get("participation_search_evidence")
    return evidence if isinstance(evidence, Mapping) else None
