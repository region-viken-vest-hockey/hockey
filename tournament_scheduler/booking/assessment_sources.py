"""Assessment source coverage and trust, separate from event matching."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.booking.calendar_evidence import (
    club_calendar_fingerprint,
    club_calendar_positive_evidence_usable,
)
from tournament_scheduler.pipeline.source_integrity import fabricated_interval_signal


def _section(problem: Mapping[str, Any] | None, name: str) -> Mapping[str, Any]:
    value = (problem or {}).get(name)
    return value if isinstance(value, Mapping) else {}


def source_claim(problem: Mapping[str, Any] | None, club: str) -> dict[str, Any]:
    """The facts about one club's calendar that decide what its silence can prove."""
    status = str(_section(problem, "club_calendar_status").get(club) or "missing")
    fabricated_signal = fabricated_interval_signal(_section(problem, "club_busy_intervals").get(club))
    if status == "known" and fabricated_signal is None:
        source_trust = "trusted"
    elif status == "untrusted":
        source_trust = "untrusted"
    elif status == "source_review_required" or fabricated_signal:
        source_trust = "source_review_required"
    else:
        source_trust = "unknown"
    detail = _section(_section(problem, "club_source_integrity_details"), club)
    return {
        "status": status,
        "source_trust": source_trust,
        # The deterministic per-club integrity verdict (complete/suspicious/
        # partial/failed) and whether the source structurally covered the
        # whole requested window. A source that is not coverage-proven can
        # never support a negative occupancy claim.
        "source_integrity": str(_section(problem, "club_source_integrity").get(club) or "unknown"),
        # Independent verifier signal: the stored intervals still look like a
        # scraper's fabricated fallback (identical duration + literal
        # midnight) even though the status above may predate the detector.
        "fabricated_placeholder_signal": fabricated_signal,
        "observed_window": {"start": detail.get("observed_start"), "end": detail.get("observed_end")},
        "coverage_proven": bool(_section(problem, "club_coverage_proven").get(club, False)),
    }


def assessment_sources(
    *,
    problem: Mapping[str, Any] | None,
    tournaments: list[Mapping[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], set[str], set[str]]:
    """Project source trust and coverage without inferring event identity."""
    source_integrity_details = _section(problem, "club_source_integrity_details")

    all_clubs = sorted(
        {
            str(t.get("host_club") or "")
            for t in tournaments
            if str(t.get("host_club") or "")
        }
        | {str(e.get("club") or "") for e in events if str(e.get("club") or "")}
    )

    sources: dict[str, dict[str, Any]] = {}
    trusted_clubs: set[str] = set()
    positive_evidence_usable_clubs: set[str] = set()
    busy_intervals = _section(problem, "club_busy_intervals")
    for club in all_clubs:
        claim = source_claim(problem, club)
        trusted = claim["source_trust"] == "trusted"
        positive_evidence_usable = club_calendar_positive_evidence_usable({**(problem or {}), "club_busy_intervals": busy_intervals}, club)
        if trusted:
            trusted_clubs.add(club)
        if positive_evidence_usable:
            positive_evidence_usable_clubs.add(club)
        integrity_detail = _section(source_integrity_details, club)
        source_supports_negative_claim = bool(
            trusted and claim["source_integrity"] == "complete" and claim["coverage_proven"]
        )
        sources[club] = {
            "club": club,
            **claim,
            "source_review_required": not trusted,
            "source_integrity_fingerprint": integrity_detail.get("fingerprint"),
            "requested_window": {
                "start": integrity_detail.get("requested_start"),
                "end": integrity_detail.get("requested_end"),
            },
            "event_observed_window": {
                "start": integrity_detail.get("event_observed_start"),
                "end": integrity_detail.get("event_observed_end"),
            },
            "source_event_count": integrity_detail.get("event_count"),
            # Absence may contribute only a derived, non-binding
            # presumed-unscheduled state when integrity and coverage prove the
            # requested tournament window was complete. It still never mutates
            # canonical cancellation or creates accepted booking authority.
            "trusted_for_negative_claim": source_supports_negative_claim,
            "event_evidence_usable": positive_evidence_usable,
            "trusted_for_positive_claim": positive_evidence_usable,
            "event_count": sum(1 for e in events if str(e.get("club") or "") == club),
            "calendar_fingerprint": club_calendar_fingerprint(problem, club),
        }
    return sources, trusted_clubs, positive_evidence_usable_clubs
