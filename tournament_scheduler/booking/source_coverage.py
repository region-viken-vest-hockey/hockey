"""Coverage claims shared by identity-loss assessment and free-ice discovery."""

from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Mapping


@lru_cache(maxsize=4096)
def _parse_date_text(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_assessment_date(value: Any) -> date | None:
    return _parse_date_text(str(value or ""))


def _date_window_covered(*, tournament_date: Any, source: Mapping[str, Any], date_window_days: int) -> bool:
    center = parse_assessment_date(tournament_date)
    if center is None:
        return False
    window_start = center - timedelta(days=max(0, int(date_window_days)))
    window_end = center + timedelta(days=max(0, int(date_window_days)))
    # Only navigated/observed coverage proves absence. Sparse event dates do not
    # establish observation of the intervening gap.
    observed = source.get("observed_window") or {}
    if not isinstance(observed, Mapping):
        return False
    observed_start = parse_assessment_date(observed.get("start"))
    observed_end = parse_assessment_date(observed.get("end"))
    if observed_start is None or observed_end is None:
        return False
    return observed_start <= window_start and observed_end >= window_end


def date_in_observed_window(day: Any, source: Mapping[str, Any]) -> bool:
    """Whether the source was read for that day. This alone does not prove complete coverage."""

    return _date_window_covered(tournament_date=day, source=source, date_window_days=0)


def source_supports_date_coverage(
    *, tournament: Mapping[str, Any], source: Mapping[str, Any] | None, date_window_days: int,
) -> tuple[bool, list[str]]:
    """Return the authoritative coverage verdict and diagnostics (including empty sources)."""
    if not source:
        return False, ["source_missing"]
    reasons: list[str] = []
    if source.get("source_trust") != "trusted":
        reasons.append("source_not_trusted")
    if source.get("source_integrity") != "complete":
        reasons.append("source_integrity_not_complete")
    if not source.get("coverage_proven"):
        reasons.append("source_coverage_not_proven")
    if not _date_window_covered(tournament_date=tournament.get("date"), source=source, date_window_days=date_window_days):
        reasons.append("tournament_window_not_covered")
    return not reasons, reasons
