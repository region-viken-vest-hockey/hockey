"""Turn ice-time evidence for one venue into the busy time the planner works on.

The planner knows only busy intervals. A venue whose ice times are declared (typed in,
imported or read live) is described the other way round: these windows are offered and
nothing else is. This module does that conversion for any ``IceTimeSourcePort``.

A day is *known* only when complete, fresh evidence covers all of it. On a known day
everything outside the offered windows is busy. On any other day only what is explicitly
blocked is busy, and the day is reported so that the caller never reads it as free.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..ports.ice_time import Completeness, IceTimeSourcePort, SourceScope, WindowKind

DAY_MINUTES = 24 * 60

Span = tuple[int, int]


@dataclass(frozen=True)
class BusySpan:
    """Busy wall-clock time on one day, in minutes from local midnight."""

    day: date
    start: int
    end: int


@dataclass(frozen=True)
class VenueIceTime:
    busy: tuple[BusySpan, ...]
    known_days: tuple[date, ...]
    unconfirmed_days: tuple[date, ...]
    expired_days: tuple[date, ...]
    contradictory_days: tuple[date, ...]

    @property
    def complete(self) -> bool:
        return not (self.unconfirmed_days or self.expired_days or self.contradictory_days)


def _merge(spans: Iterable[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _complement(spans: Iterable[Span]) -> list[Span]:
    free: list[Span] = []
    cursor = 0
    for start, end in _merge(spans):
        if cursor < start:
            free.append((cursor, start))
        cursor = end
    if cursor < DAY_MINUTES:
        free.append((cursor, DAY_MINUTES))
    return free


def _overlap(a: Sequence[Span], b: Sequence[Span]) -> bool:
    return any(x[0] < y[1] and y[0] < x[1] for x in a for y in b)


def _on_day(starts_at: datetime, ends_at: datetime, day: date, zone: ZoneInfo) -> list[Span]:
    """Wall-clock minutes of an interval on *day*; an interval past midnight is cut there."""
    start, end = starts_at.astimezone(zone), ends_at.astimezone(zone)
    first = 0 if start.date() < day else start.hour * 60 + start.minute
    last = DAY_MINUTES if end.date() > day else end.hour * 60 + end.minute
    return [(first, last)] if start.date() <= day <= end.date() and first < last else []


def venue_ice_time(
    sources: Sequence[IceTimeSourcePort], *, venue_id: str, timezone: str,
    first_day: date, last_day: date, now: datetime,
) -> VenueIceTime:
    """Combine *sources* for one venue. Sources that disagree about a day are never ranked."""
    zone = ZoneInfo(timezone)
    busy: list[BusySpan] = []
    known: list[date] = []
    unconfirmed: list[date] = []
    expired: list[date] = []
    contradictory: list[date] = []
    day = first_day
    while day <= last_day:
        scope = SourceScope(venue_id, datetime.combine(day, time(), zone),
                            datetime.combine(day + timedelta(days=1), time(), zone))
        taken: list[list[Span]] = []
        offers: list[list[Span]] = []
        offering: list[int] = []
        is_expired = False
        for index, source in enumerate(sources):
            windows = [w for w in source.allocations(scope) if w.venue_id == venue_id]
            blocked = [s for w in windows if w.kind is WindowKind.BLOCKED
                       for s in _on_day(w.starts_at, w.ends_at, day, zone)]
            blocked += [s for e in source.observed_events(scope) if e.venue_id == venue_id
                        for s in _on_day(e.starts_at, e.ends_at, day, zone)]
            taken.append(_merge(blocked))
            coverage = source.coverage(scope)
            if not coverage or any(c.completeness is not Completeness.COMPLETE for c in coverage):
                continue
            if not all(c.is_fresh(now) for c in coverage):
                is_expired = True
                continue
            available = [s for w in windows if w.kind is WindowKind.AVAILABLE
                         for s in _on_day(w.starts_at, w.ends_at, day, zone)]
            # Blocked time inside an offered window of the same source is a withdrawal.
            offers.append(_complement(_complement(available) + blocked))
            offering.append(index)
        disagree = any(offer != offers[0] for offer in offers) or any(
            _overlap(offer, spans)
            for index, offer in zip(offering, offers)
            for other, spans in enumerate(taken) if other != index
        )
        spans = [s for blocked in taken for s in blocked]
        for offer in offers:
            spans += _complement(offer)
        busy += [BusySpan(day, start, end) for start, end in _merge(spans)]
        if disagree:
            contradictory.append(day)
        elif offers:
            known.append(day)
        elif is_expired:
            expired.append(day)
        else:
            unconfirmed.append(day)
        day += timedelta(days=1)
    return VenueIceTime(tuple(busy), tuple(known), tuple(unconfirmed), tuple(expired), tuple(contradictory))


__all__ = ["BusySpan", "DAY_MINUTES", "VenueIceTime", "venue_ice_time"]
