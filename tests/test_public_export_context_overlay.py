"""Calendar-evidence overlay for the frozen public export context."""

from __future__ import annotations

import copy
from pathlib import Path

from tournament_scheduler.pipeline.calendar_viewer import generate_html
from tournament_scheduler.pipeline.public_export_context import (
    fingerprint_public_export_context,
    overlay_canonical_calendar_evidence,
)

PROMOTED = "2026-09-17T16:16:29"
REFRESHED = "2026-12-20T16:06:14+00:00"


def _context() -> dict:
    return {
        "calendar": {
            "_meta": {"updated_at": "2026-09-18T15:56:09"},
            "source_count": 2,
            "total_events": 30,
            "sources": {
                "Asker": {"event_count": 10, "events": [], "scrape_timestamp": PROMOTED, "blocked": False},
                "Jar": {"event_count": 20, "events": [], "scrape_timestamp": PROMOTED, "blocked": False},
            },
        },
        "scrape": {"source_count": 2, "total_events": 30, "updated_at": "2026-09-18T13:56:09", "blocked": []},
    }


def _evidence() -> dict:
    return {
        "refreshed_at": REFRESHED,
        "calendar_fingerprint": "abc",
        "sources": [
            {"name": "Asker", "event_count": 12, "fetched_at": REFRESHED, "blocked": False},
            {"name": "Jar", "event_count": 25, "fetched_at": REFRESHED, "blocked": False},
        ],
    }


def test_overlay_takes_freshness_and_counts_from_canonical_evidence() -> None:
    result = overlay_canonical_calendar_evidence(_context(), _evidence())

    assert result["scrape"]["updated_at"] == REFRESHED
    assert result["scrape"]["total_events"] == 37 == result["calendar"]["total_events"]
    assert result["calendar"]["_meta"]["updated_at"] == REFRESHED
    asker = result["calendar"]["sources"]["Asker"]
    assert (asker["event_count"], asker["scrape_timestamp"]) == (12, REFRESHED)
    assert asker["events_scrape_timestamp"] == PROMOTED
    assert result["calendar_evidence_overlay"]["promoted_scrape_updated_at"] == "2026-09-18T13:56:09"


def test_overlay_never_mutates_the_verified_context() -> None:
    context = _context()
    before = copy.deepcopy(context)
    fingerprint = fingerprint_public_export_context(context)

    overlay_canonical_calendar_evidence(context, _evidence())

    assert context == before
    assert fingerprint_public_export_context(context) == fingerprint


def test_overlay_is_a_noop_without_usable_evidence() -> None:
    context = _context()
    assert overlay_canonical_calendar_evidence(context, None) is context
    assert overlay_canonical_calendar_evidence(context, {"sources": []}) is context
    unknown = {"refreshed_at": REFRESHED, "sources": [{"name": "Nope", "event_count": 1, "fetched_at": REFRESHED}]}
    assert overlay_canonical_calendar_evidence(context, unknown) is context
    assert overlay_canonical_calendar_evidence(None, _evidence()) is None


def test_viewer_shows_fresh_age_and_flags_older_event_listing(tmp_path: Path) -> None:
    overlaid = overlay_canonical_calendar_evidence(_context(), _evidence())
    html = Path(generate_html(export_dir=str(tmp_path), data=overlaid["calendar"])).read_text(encoding="utf-8")

    assert "(12 hendelser," in html and "(25 hendelser," in html
    assert "hendelsesliste fra" in html
