"""Ready-to-send messages that tell each club what one publication changed for it.

The text is generated from the public change list alone, so it can never say
anything that the change page does not. This module owns the wording and the HTML
section; :mod:`tournament_scheduler.publication.club_changes` owns who is told.
"""

from __future__ import annotations

import html as _html
from typing import Any, Mapping

from .change_labels import UNKNOWN, date_label, interval_label, local_publication_time, time_label

_EVENT_ORDER = ("cancelled", "removed", "changed", "added", "restored")
_EVENT_WORDS = {
    "cancelled": "AVLYST",
    "removed": "FJERNET",
    "changed": "ENDRET",
    "added": "NY",
    "restored": "SPILLES LIKEVEL",
}
_FACT_LABELS = {"arena": "Ny arena", "host_club": "Ny vertsklubb", "age_group": "Ny aldersgruppe"}


def _what_changed(entry: Mapping[str, Any]) -> list[str]:
    item = entry["item"]
    before, after = item["before"], item["after"]
    changed = set(item.get("changed_facts") or [])
    parts: list[str] = []
    if "date" in changed:
        parts.append(f"Ny dato: {date_label(after['date'])} (var {date_label(before['date'])}).")
    if changed & {"start_time", "end_time"}:
        parts.append(f"Ny tid: {interval_label(after)} (var {interval_label(before)}).")
    parts += [
        f"{label}: {after[field] or UNKNOWN} (var {before[field] or UNKNOWN})."
        for field, label in _FACT_LABELS.items()
        if field in changed
    ]
    if entry["joined"]:
        parts.append(f"Nye lag fra dere: {', '.join(entry['joined'])}.")
    if entry["left"]:
        parts.append(f"Deltar ikke lenger fra dere: {', '.join(entry['left'])}.")
    participants = item.get("participants") or {}
    if not (entry["joined"] or entry["left"]) and (participants.get("joined") or participants.get("left")):
        parts.append("Andre deltakende lag er endret.")
    return parts


def _line(entry: Mapping[str, Any]) -> str:
    item = entry["item"]
    event = item["event"]
    facts = item["after"] or item["before"]
    called_off = event in ("cancelled", "removed")
    if called_off:
        # Name the slot people have in their calendars, not one edited alongside.
        facts = item["before"]
    where = ", ".join(facts[field] for field in ("age_group", "arena") if facts.get(field))
    parts = [f"{_EVENT_WORDS[event]}: {where}, {date_label(facts.get('date'))} kl. {interval_label(facts)}."]
    if event == "changed":
        parts += _what_changed(entry)
    if entry["teams"]:
        parts.append(f"{'Gjaldt' if called_off else 'Lag'}: {', '.join(entry['teams'])}.")
    if entry["hosts"]:
        parts.append("Dere var vertskap." if called_off else "Dere er vertskap.")
    parts.append("Slett den i Spond." if called_off else "Oppdater Spond.")
    return "- " + " ".join(parts)


def _is_upcoming(item: Mapping[str, Any], published_day: str) -> bool:
    days = [side["date"] for side in (item["before"], item["after"]) if side and side.get("date")]
    return not days or max(days) >= published_day


def club_messages(clubs: Mapping[str, list[dict[str, Any]]], *, published_at: str) -> dict[str, str]:
    """Return one plain-text message per club that has an upcoming change."""

    published = local_publication_time(published_at)
    published_day = published.date().isoformat() if published else ""
    messages: dict[str, str] = {}
    for club, entries in clubs.items():
        upcoming = [entry for entry in entries if _is_upcoming(entry["item"], published_day)]
        if not upcoming:
            continue
        upcoming.sort(key=lambda entry: _EVENT_ORDER.index(entry["item"]["event"]))
        when = time_label(published_at)
        heading = f"Endringer i sesongplanen for {club}" + (f", publisert {when}" if when else "")
        messages[club] = "\n".join([f"{heading}:", "", *(_line(entry) for entry in upcoming)])
    return messages


def render_section(messages: Mapping[str, str]) -> str:
    """Render the messages as one collapsed block per club, or ``""`` without any."""

    if not messages:
        return ""
    blocks = "".join(
        f'<details class="club-message"><summary>{_html.escape(club)}</summary>'
        f"<pre>{_html.escape(text)}</pre>"
        '<button type="button" class="club-message-copy">Kopier meldingen</button></details>'
        for club, text in messages.items()
    )
    return (
        '<section class="report-section" id="club-messages"><div class="section-head">'
        f"<h2>Melding til hver klubb ({len(messages)})</h2></div>"
        '<p class="change-meta">Gjelder bare turneringer som ikke er spilt.</p>'
        f'<div class="change-list">{blocks}</div></section>'
    )


__all__ = ["club_messages", "render_section"]
