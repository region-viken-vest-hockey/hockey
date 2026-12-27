"""Render the overview of what a publish changes, as plain text tables."""

from __future__ import annotations

from os.path import commonprefix
from typing import Any, Iterable, Mapping, Sequence

from tournament_scheduler.publication.baseline import participant_parts

_CELL_LIMIT = 48
_ID_LIMIT = 10
_KNOWN = ("Turnering", "Dato", "Gruppe", "Vert")
_FACTS = {
    "date": "Dato",
    "start_time": "Start",
    "end_time": "Slutt",
    "duration_minutes": "Varighet (min)",
    "arena": "Arena",
    "host_club": "Vertsklubb",
    "age_group": "Aldersgruppe",
    "participants": "Lag",
    "guest_slots": "Gjesteplasser",
    "guest_places": "Gjesteplasser",
    "games": "Kampoppsett",
    "cancelled": "Avlyst",
    "cancellation_reason": "Avlysningsårsak",
}
_STATE_NAMES = {
    "booking": "Booking",
    "booking_status": "Bookinggrunnlag",
    "calendar": "Kalender",
    "approval": "Godkjenning",
    "locked": "Låst",
}
# As on the season page: everything except a booked tournament reads as not confirmed.
_BOOKED = "booked"
_NOT_BOOKED = {
    "not_booked": "ikke booket",
    "action_required": "krever oppfølging",
    "changed_slot_review": "endret tid må vurderes",
    "presumed_unscheduled": "trolig ikke booket",
    "unknown": "ukjent",
}
_APPROVALS = {
    "approved": "godkjent",
    "pending_review": "ikke godkjent ennå",
    "stale_approval": "godkjenningen er utdatert",
}
_GUEST_STATES = {"open": "ledig", "filled": "fylt", "released": "frigitt"}
_CALENDAR = {
    "associated": "booket i kalenderen",
    "competing_candidates": "flere mulige bookinger",
    "manually_asserted": "bekreftet manuelt",
    "proposed_unchanged": "mulig booking på samme tid",
    "proposed_changed_slot": "mulig booking på en annen tid",
    "ambiguous": "uklar",
    "unmatched": "ikke funnet i kalenderen",
    "not_checkable": "kan ikke kontrolleres",
    "presumed_unscheduled": "trolig ikke booket",
}
_PAGES = {
    "added": "ny fil",
    "removed": "fjernes",
    "appearance": "bare utseende eller kode",
    "metadata": "bare tidspunkt, revisjon eller andre metadata",
}


def _text(value: Any) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return "ja" if value else "nei"
    return " ".join(str(value).split())


def _cut(text: str, start: int) -> str:
    lead = "…" if start else ""
    text = lead + text[start:]
    return text if len(text) <= _CELL_LIMIT else f"{text[: _CELL_LIMIT - 1]}…"


def _shorten(before: str, after: str) -> tuple[str, str]:
    """Cut long values so that the part where they start to differ is kept."""

    if max(len(before), len(after)) <= _CELL_LIMIT:
        return before, after
    same = len(commonprefix([before, after]))
    start = max(0, same - 15) if same > _CELL_LIMIT // 2 else 0
    return _cut(before, start), _cut(after, start)


def _guests(value: Any) -> str:
    """Guest places, from the season (a list of places) or from the season page (counts)."""

    if isinstance(value, Mapping):
        counts = {"open": value.get("o"), "filled": value.get("f"), "released": value.get("rel")}
        return ", ".join(f"{count} {_GUEST_STATES[name]}" for name, count in counts.items() if count) or "ingen"
    places = []
    for place in value or []:
        team = place.get("external_team")
        name = team.get("label") or team.get("club") if isinstance(team, Mapping) else team
        state = str(place.get("status") or "ukjent")
        places.append(_GUEST_STATES.get(state, state) + (f": {name}" if name else ""))
    return ", ".join(places) or "ingen"


def _teams(value: Any) -> set[str]:
    return {participant_parts(str(key))[1] or str(key) for key in value or []}


def _before_after(row: Mapping[str, Any]) -> tuple[str, str]:
    before, after = row.get("before"), row.get("after")
    if row["change"] == "participants":
        old, new = _teams(before), _teams(after)
        if old != new:
            return ", ".join(f"-{team}" for team in sorted(old - new)) or "–", ", ".join(
                f"+{team}" for team in sorted(new - old)
            ) or "–"
        return "de samme lagene", "andre opplysninger om lagene"
    if row["change"] in ("guest_slots", "guest_places"):
        old_places, new_places = _guests(before), _guests(after)
        return _shorten(old_places, new_places) if old_places != new_places else (old_places, "andre detaljer")
    if isinstance(before, list) or isinstance(after, list):
        return "", "endret"
    return _shorten(_text(before), _text(after))


def _state(change: str, value: Any) -> str:
    if value is None:
        return "nei" if change == "locked" else "–"
    if change == "booking":
        return "booket" if value == _BOOKED else f"ikke bekreftet ({_NOT_BOOKED.get(value, _text(value))})"
    labels = {"calendar": _CALENDAR, "approval": _APPROVALS}.get(change, {})
    return labels.get(value, _text(value))


def _table(headings: Iterable[str], rows: list[list[str]]) -> list[str]:
    table = [list(headings), *rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(table[0]))]
    lines = ["  " + "  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip() for row in table]
    lines.insert(1, "  " + "  ".join("-" * width for width in widths))
    return lines


def _tournament_lines(tournaments: Mapping[str, Any]) -> list[str]:
    summary = tournaments.get("summary")
    if tournaments["status"] == "not_determinable":
        lines = [
            "Turneringer: KAN IKKE BEKREFTES mot den publiserte eksporten",
            f"  Årsak: {tournaments.get('reason') or 'ukjent'}",
        ]
    elif summary:
        lines = [
            f"Turneringer: {summary['changed']} endret, {summary['added']} lagt til, "
            f"{summary['removed']} fjernet, {summary['unchanged']} uendret"
        ]
    else:
        lines = ["Turneringer: ingen endringer"]
    return lines + _fact_table(tournaments["rows"])


def _known(row: Mapping[str, Any]) -> list[str]:
    return [row["id"], *(_text(row.get(name)) for name in ("date", "age_group", "host_club"))]


def _fact_table(changes: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = []
    for row in changes:
        if row["change"] in ("added", "removed"):
            rows.append([*_known(row), "Lagt til" if row["change"] == "added" else "Fjernet", "", ""])
        else:
            rows.append([*_known(row), _FACTS.get(row["change"], row["change"]), *_before_after(row)])
    return _table((*_KNOWN, "Endring", "Publisert", "Ny"), rows) if rows else []


def _state_table(changes: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = []
    for row in changes:
        if row["change"] == "details":
            continue
        values = [_state(row["change"], row[side]) for side in ("before", "after")]
        rows.append([*_known(row), _STATE_NAMES[row["change"]], *values])
    lines = _table((*_KNOWN, "Status", "Publisert", "Ny"), rows) if rows else []
    # One change to the page layout can touch every tournament, which would bury the rows above.
    if details := [row["id"] for row in changes if row["change"] == "details"]:
        more = f" og {len(details) - _ID_LIMIT} til" if len(details) > _ID_LIMIT else ""
        lines.append(f"  Bare andre detaljer er endret for {len(details)}: {', '.join(details[:_ID_LIMIT])}{more}")
    return lines


def _page_text(entry: Mapping[str, Any]) -> str:
    if entry["change"] != "content":
        return _PAGES[entry["change"]]
    parts = [f"{entry['values']} verdier"] if entry["values"] else []
    if entry["lines_added"] or entry["lines_removed"]:
        parts.append(f"tekst: {entry['lines_added']} linjer inn, {entry['lines_removed']} ut")
    if entry["appearance_differs"]:
        parts.append("utseende eller kode")
    return "innhold endret" + (f" ({'; '.join(parts)})" if parts else "")


def render_changes(changes: Mapping[str, Any]) -> str:
    lines = ["Endringer fra publisert versjon"]
    if changes["first_publication"]:
        lines.append("Ingenting er publisert fra før, så alt er nytt.")
    else:
        lines.append(f"Publisert: {changes.get('published_run_id') or 'ukjent'}   Ny eksport: {changes['export']}")
        lines += ["", *_tournament_lines(changes["tournaments"])]
    if changes["page_only"]:
        unknown = changes["tournaments"]["status"] == "not_determinable"
        heading = (
            "Forskjeller mellom turneringene på sesongsidene:"
            if unknown
            else "Sesongsiden viser også disse forskjellene, som turneringsdataene IKKE forklarer:"
        )
        lines += ["", heading, *_fact_table(changes["page_only"])]
    if changes["states"]:
        count = len({row["id"] for row in changes["states"]})
        lines += ["", f"Booking og godkjenning: {count} turneringer endret", *_state_table(changes["states"])]
    pages = changes["pages"]
    lines += ["", f"Offentlige filer: {len(pages)} endret" if pages else "Offentlige filer: ingen endringer"]
    if pages:
        lines += _table(("Fil", "Endring"), [[entry["path"], _page_text(entry)] for entry in pages])
    return "\n".join([*lines, "", f"Bekreftelseskode: {changes['code']}", ""])


__all__ = ["render_changes"]
