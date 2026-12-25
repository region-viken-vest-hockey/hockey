"""Re-enumeration of one previously reported repair option from the current plan."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from tournament_scheduler.repair.dispatch import _options_for_finding
from tournament_scheduler.season.findings import _findings_for_option, _infer_finding_id, _require_finding


def locate_option(
    plan: Mapping[str, Any],
    problem: Mapping[str, Any],
    findings: List[Dict[str, Any]],
    option_id: str,
    *,
    finding_id: Optional[str],
    age_group: Optional[str],
    dimensions: Iterable[str],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Re-enumerate one option from the current plan; ``(None, None)`` when it no longer exists."""

    if finding_id:
        candidates = [_require_finding(findings, finding_id, age_group=age_group)]
    else:
        inferred = _infer_finding_id(option_id, findings)
        candidates = [inferred] if inferred is not None else _findings_for_option(findings, option_id)
    for finding in candidates:
        options, _rejected, _families = _options_for_finding(
            plan, problem, finding, allow_search=True, dimensions=dimensions
        )
        found = next((entry for entry in options if entry["option_id"] == option_id), None)
        if found is not None:
            return found, finding
    return None, None
