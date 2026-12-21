"""Operator-acceptance/search-evidence matching for participation deviations.

Split out of :mod:`tournament_scheduler.participation.targets`, which re-exports
these names so the public contract is unchanged.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Tuple

TeamIdentity = Tuple[str, str, str]


def _evidence_entries(raw: Any) -> List[Mapping[str, Any]]:
    """Normalize one identity's search/acceptance evidence into a list.

    A caller may attach a single evidence mapping (the original contract) or a
    sequence of mappings when the same team has a separate acceptance/outcome per
    deviation scope (season, before-christmas, after-christmas).
    """
    if isinstance(raw, Mapping):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return [entry for entry in raw if isinstance(entry, Mapping)]
    return []


def evidence_covers_deviation(
    evidence: Mapping[str, Any],
    *,
    scope: str,
    direction: str,
    actual: int,
    target: int,
) -> bool:
    """True when one evidence/acceptance entry still explains this deviation.

    Coverage is deliberately contextual rather than unconditional. An entry may
    narrow itself with ``scope``, ``direction``, ``target`` and
    ``accepted_deviation`` (the signed deviation the operator/search outcome
    applies to). A target change, a direction flip or a deviation worse than the
    accepted bound therefore stops the entry applying, instead of silently
    masking an avoidable regression. Entries that declare none of these fields
    keep the original unconditional behaviour.
    """
    declared_scope = evidence.get("scope")
    if declared_scope is not None and str(declared_scope) != scope:
        return False
    declared_direction = evidence.get("direction")
    if declared_direction is not None and str(declared_direction) != direction:
        return False
    declared_target = evidence.get("target")
    if isinstance(declared_target, int) and not isinstance(declared_target, bool):
        if declared_target != target:
            return False
    bound = evidence.get("accepted_deviation")
    if isinstance(bound, int) and not isinstance(bound, bool):
        if abs(actual - target) > abs(bound):
            return False
    return True


def search_evidence_from_acceptances(
    records: Iterable[Mapping[str, Any]],
) -> Dict[TeamIdentity, List[Dict[str, Any]]]:
    """Group persisted operator acceptances into verifier ``search_evidence``.

    The acceptance record shape is owned by the canonical season-store layer, but
    the mapping into the verifier evidence contract (keyed by team identity,
    each entry a mapping with ``status``/coverage fields) belongs here, next to
    :func:`evidence_covers_deviation`, so every canonical verification path
    builds the exact same evidence.
    """
    evidence: Dict[TeamIdentity, List[Dict[str, Any]]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            continue
        identity = (
            str(record.get("club") or ""),
            str(record.get("label") or ""),
            str(record.get("age_group") or ""),
        )
        evidence.setdefault(identity, []).append(dict(record))
    return evidence
