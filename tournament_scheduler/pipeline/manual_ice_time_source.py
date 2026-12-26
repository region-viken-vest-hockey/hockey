"""Stage 2 source for a club whose ice times are entered by hand.

A ``Kilder`` row of type ``manual_ice_time`` needs no URL, network or credentials. The
ice times are the manual snapshots in the workspace's ``ice_time`` directory, written by
``rvv-miniputt sources set-ice-time`` or by the local operate app. They become ordinary
busy events, so planning and verification treat the club like any other.

Ice times that are missing, not confirmed as complete, expired or contradictory are
never read as free ice: the source is blocked or reported as partial coverage.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from tournament_scheduler.application.ice_time_sources.daily_ice_time import DAY_MINUTES, VenueIceTime, venue_ice_time
from tournament_scheduler.infrastructure.ice_time.manual import ManualSnapshotStore, manual_source
from tournament_scheduler.infrastructure.ice_time.snapshot import IceTimeSnapshot

from ..clubs.registry import canonical_arena_name
from ..models import CalendarEvent
from .scraper_event_helpers import _events_to_dicts
from .source_capability import SourceCapability

DEFAULT_ICE_TIME_DIR = "ice_time"
BUSY_EVENT_NAME = "Utenfor istiden klubben har oppgitt"
_HINT = (
    "Legg inn istidene med `rvv-miniputt sources set-ice-time`, og bekreft at listen er "
    "komplett med --complete og --valid-until. Kjør deretter `rvv-miniputt run` på nytt."
)


def load_manual_snapshots(directory: Path) -> list[IceTimeSnapshot]:
    """Read every manual snapshot. An unreadable file raises: it may describe any venue."""
    store = ManualSnapshotStore(directory)
    snapshots = []
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        if path.name.startswith("."):
            continue
        try:
            snapshots.append(store.load(path.stem))
        except Exception as exc:
            raise ValueError(f"Istidsfilen {path} kan ikke leses: {exc}") from exc
    return snapshots


def _days(days: Sequence[date]) -> str:
    shown = f"{days[0].isoformat()} til {days[-1].isoformat()}" if len(days) > 1 else days[0].isoformat()
    return f"{len(days)} dag(er), {shown}"


def _problems(ice: VenueIceTime) -> list[str]:
    problems = []
    if ice.unconfirmed_days:
        problems.append(f"Istidene er ikke bekreftet som komplette for {_days(ice.unconfirmed_days)}.")
    if ice.expired_days:
        problems.append(f"Bekreftelsen av istidene er utløpt for {_days(ice.expired_days)}.")
    if ice.contradictory_days:
        problems.append(f"To istidskilder motsier hverandre for {_days(ice.contradictory_days)}.")
    return problems


def _events(ice: VenueIceTime, arena: str) -> list[CalendarEvent]:
    return [
        CalendarEvent(
            date=span.day.strftime("%d.%m.%Y"), name=BUSY_EVENT_NAME,
            datetime=datetime.combine(span.day, time()) + timedelta(minutes=span.start),
            duration_minutes=min(span.end, DAY_MINUTES) - span.start, location=arena,
        )
        for span in ice.busy
    ]


def _provenance(snapshot: IceTimeSnapshot) -> dict[str, Any]:
    ref = snapshot.source
    return {
        "source_id": ref.source_id, "revision": snapshot.revision, "entered_by": ref.actor,
        "document": ref.document, "captured_at": ref.captured_at.isoformat(),
        "completeness": snapshot.completeness.value,
        "valid_until": snapshot.fresh_until.isoformat() if snapshot.fresh_until else None,
    }


def _blocked(reason: str) -> dict[str, Any]:
    return {"blocked": True, "block_reason": reason, "recovery_hint": _HINT}


def run_manual_ice_time_source(
    source_cfg: Mapping[str, Any], capability: SourceCapability,
    start_date: datetime, end_date: datetime, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Return the fields this source adds to its Stage 2 result."""
    arena = capability.arena
    if capability.club is None or arena is None:
        return _blocked(f"Kilden '{source_cfg.get('name')}' er ikke en kjent klubb eller ishall.")
    directory = Path(str(source_cfg.get("ice_time_dir") or DEFAULT_ICE_TIME_DIR))
    try:
        snapshots = [s for s in load_manual_snapshots(directory)
                     if (canonical_arena_name(s.scope.venue_id) or s.scope.venue_id) == arena]
    except ValueError as exc:
        return _blocked(str(exc))
    if not snapshots:
        return _blocked(f"Ingen istider er lagt inn for {arena} i {directory}.")
    zones = {s.source.timezone for s in snapshots}
    venues = {s.scope.venue_id for s in snapshots}
    if len(zones) > 1 or len(venues) > 1:
        return _blocked(f"Istidene for {arena} bruker ulike tidssoner eller navn på ishallen.")
    first, last = start_date.date(), end_date.date()
    ice = venue_ice_time(
        [manual_source(s) for s in snapshots], venue_id=venues.pop(), timezone=zones.pop(),
        first_day=first, last_day=last, now=now or datetime.now(timezone.utc),
    )
    problems = _problems(ice)
    if not ice.known_days and not ice.busy:
        return _blocked(" ".join(problems))
    events = _events(ice, arena)
    return {
        "events": _events_to_dicts(events, club_name=capability.club, source_arena=arena),
        "event_count": len(events),
        "coverage": {
            "status": "complete" if ice.complete else "partial",
            "navigation_complete": ice.complete,
            "requested_start": first.isoformat(), "requested_end": last.isoformat(),
            "observed_start": ice.known_days[0].isoformat() if ice.known_days else None,
            "observed_end": ice.known_days[-1].isoformat() if ice.known_days else None,
            "exceptions": problems,
        },
        "manual_ice_time": [_provenance(s) for s in snapshots],
    }


__all__ = ["BUSY_EVENT_NAME", "DEFAULT_ICE_TIME_DIR", "load_manual_snapshots", "run_manual_ice_time_source"]
