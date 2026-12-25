"""Render the public page that shows what one publication changed.

The facts and codes come from
:func:`tournament_scheduler.publication.public_changes.public_publication_changes`.
This module owns only the Norwegian labels and the HTML, and escapes every value.
"""

from __future__ import annotations

import html as _html
from datetime import date, datetime
from typing import Any, Mapping

from ..html.data_computation import _OSLO_TZ, ICON_CALENDAR, ICON_CLIPBOARD
from ..html.templates import PUBLICATION_CHANGES, STYLES_CSS
from ..publication.public_changes import (
    FINDING_PLAYING_TIME,
    GUEST_SLOT_STATUSES,
    SOURCE_CALENDAR,
    SOURCE_CLUB_REQUEST,
    SOURCE_TEAM_RETIREMENT,
)

_WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
_MONTHS = (
    "januar", "februar", "mars", "april", "mai", "juni",
    "juli", "august", "september", "oktober", "november", "desember",
)
_UNKNOWN = "ukjent"

# Section order on the page: event -> (heading, word in the summary).
_EVENTS = {
    "cancelled": ("Avlyst", "avlyst"),
    "restored": ("Gjenopptatt etter avlysning", "gjenopptatt"),
    "added": ("Lagt til", "lagt til"),
    "removed": ("Fjernet", "fjernet"),
    "changed": ("Endret", "endret"),
}
_SOURCE_LABELS = {
    SOURCE_CALENDAR: "Booking i ishallens kalender",
    SOURCE_CLUB_REQUEST: "Tilbakemelding fra klubb",
    SOURCE_TEAM_RETIREMENT: "Lag er trukket fra sesongen",
}
_FINDING_LABELS = {
    FINDING_PLAYING_TIME: "Bekreftet istid er kortere enn den planlagte spilletiden trenger.",
}
_TEXT_FACT_LABELS = {"arena": "Arena", "host_club": "Vertsklubb", "age_group": "Aldersgruppe"}
_GUEST_LABELS = {"open": "ledig", "filled": "fylt", "released": "frigitt"}


def _esc(value: Any) -> str:
    return _html.escape(str(value), quote=True)


def _date_label(value: Any) -> str:
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return _UNKNOWN
    return f"{_WEEKDAYS[day.weekday()]} {day.day}. {_MONTHS[day.month - 1]} {day.year}"


def _time_label(value: Any) -> str:
    """A publication time in Norwegian local time, or ``""`` when it cannot be read."""

    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        return ""
    local = moment.astimezone(_OSLO_TZ)
    return f"{local.day}. {_MONTHS[local.month - 1]} {local.year} kl. {local:%H:%M}"


def _interval(facts: Mapping[str, Any]) -> str:
    start, end = facts.get("start_time"), facts.get("end_time")
    if start and end:
        return f"{start}–{end}"
    return str(start or _UNKNOWN)


def _row(label: str, value_html: str) -> str:
    return f"<div><dt>{_esc(label)}</dt><dd>{value_html}</dd></div>"


def _change(label: str, before: str, after: str, unit: str = "") -> str:
    return _row(label, f"{_esc(before)} &rarr; <strong>{_esc(after)}</strong>{_esc(unit)}")


def _guest_label(counts: Mapping[str, int]) -> str:
    parts = [f"{counts[status]} {_GUEST_LABELS[status]}" for status in GUEST_SLOT_STATUSES if counts.get(status)]
    return ", ".join(parts) or "ingen"


def _changed_rows(item: Mapping[str, Any]) -> list[str]:
    before, after = item["before"], item["after"]
    changed = set(item.get("changed_facts") or [])
    rows: list[str] = []
    if "date" in changed:
        rows.append(_change("Dato", _date_label(before["date"]), _date_label(after["date"])))
    if changed & {"start_time", "end_time"}:
        old, new = _esc(_interval(before)), _esc(_interval(after))
        rows.append(
            _row("Tid", f'<span class="change-nowrap">{old} &rarr;</span> <strong class="change-nowrap">{new}</strong>')
        )
    if "duration_minutes" in changed:
        rows.append(
            _change("Varighet", str(before["duration_minutes"] or _UNKNOWN),
                    str(after["duration_minutes"] or _UNKNOWN), " min")
        )
    for field, label in _TEXT_FACT_LABELS.items():
        if field in changed:
            rows.append(_change(label, before[field] or _UNKNOWN, after[field] or _UNKNOWN))
    participants = item.get("participants") or {}
    if participants.get("joined"):
        rows.append(_row("Nye lag", _esc(", ".join(participants["joined"]))))
    if participants.get("left"):
        rows.append(_row("Lag ut", _esc(", ".join(participants["left"]))))
    if guests := item.get("guest_slots"):
        labels = [_guest_label(guests[side]) for side in ("before", "after")]
        rows.append(
            _change("Gjesteplasser", *labels) if labels[0] != labels[1] else _row("Gjesteplasser", "Gjestelag er endret")
        )
    if item.get("cancellation_updated"):
        rows.append(_row("Avlysning", "Begrunnelsen for avlysningen er oppdatert"))
    return rows


def _card(item: Mapping[str, Any]) -> str:
    facts = item.get("after") or item.get("before") or {}
    if item["event"] in ("added", "removed"):
        duration = f" ({facts['duration_minutes']} min)" if facts.get("duration_minutes") else ""
        rows = [_row("Tid", _esc(_interval(facts) + duration))]
    else:
        rows = _changed_rows(item)
    if item["event"] in ("cancelled", "restored") and "start_time" not in item["changed_facts"]:
        rows.insert(0, _row("Tid", _esc(_interval(facts))))
    if sources := [_SOURCE_LABELS[code] for code in item.get("sources") or [] if code in _SOURCE_LABELS]:
        rows.append(_row("Årsak/kilde", _esc(", ".join(sources))))
    rows += [_row("Merknad", _esc(_FINDING_LABELS[code])) for code in item.get("findings") or [] if code in _FINDING_LABELS]
    title = " · ".join(facts[field] for field in ("age_group", "host_club") if facts.get(field))
    meta = [facts.get("arena"), _date_label(facts["date"]) if facts.get("date") else ""]
    meta_html = "".join(f"{_esc(part)} · " for part in meta if part)
    return (
        f'<article class="change-card" id="t-{_esc(item["tournament_id"])}">'
        f"<h3>{_esc(title or item['tournament_id'])}</h3>"
        f'<p class="change-meta">{meta_html}<span class="change-nowrap">{_esc(item["tournament_id"])}</span></p>'
        f'<dl class="change-rows">{"".join(rows)}</dl></article>'
    )


def _section(event: str, items: list[Mapping[str, Any]]) -> str:
    return (
        f'<section class="report-section" id="{event}"><div class="section-head">'
        f"<h2>{_esc(_EVENTS[event][0])} ({len(items)})</h2></div>"
        f'<div class="change-list">{"".join(_card(item) for item in items)}</div></section>'
    )


def render_html(changes: Mapping[str, Any], *, published_at: str) -> str:
    """Render the change page for the publication made at *published_at*."""

    items = list(changes.get("items") or [])
    groups = {event: [item for item in items if item["event"] == event] for event in _EVENTS}
    compared_with = _time_label(changes.get("compared_with"))
    if changes.get("first_publication"):
        headline = "Første publisering"
        intro = "Det finnes ingen tidligere publisering av sesongen å sammenligne med."
    else:
        headline = (
            f"{len(items)} {'turnering' if len(items) == 1 else 'turneringer'} berørt" if items else "Ingen turneringer er endret"
        )
        counts = ", ".join(f"{len(group)} {_EVENTS[event][1]}" for event, group in groups.items() if group)
        intro = " ".join(
            part
            for part in (
                f"{counts[:1].upper()}{counts[1:]}." if counts else "",
                f"Sammenlignet med publiseringen {compared_with}." if compared_with else "",
            )
            if part
        )
    published = _time_label(published_at)
    parts = {
        "$STYLES$": STYLES_CSS,
        "$NAV$": (
            f'<a href="../../../latest/"><span class="nav-icon">{ICON_CALENDAR}</span> Sesongplan</a>'
            f'<a href="../../"><span class="nav-icon">{ICON_CLIPBOARD}</span> Publiseringshistorikk</a>'
        ),
        "$SUBTITLE$": _esc(f"Publisert {published}" if published else ""),
        "$HEADLINE$": _esc(headline),
        "$INTRO$": _esc(intro),
        "$SECTIONS$": "".join(_section(event, group) for event, group in groups.items() if group),
    }
    page = PUBLICATION_CHANGES
    for token, value in parts.items():
        page = page.replace(token, value)
    return page


__all__ = ["render_html"]
