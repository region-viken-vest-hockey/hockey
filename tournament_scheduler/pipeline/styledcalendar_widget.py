"""Which StyledCalendar widget a configured calendar page shows."""

from __future__ import annotations

from urllib.parse import urlsplit

_EMBED_HOST = "embed.styledcalendar.com"
# The hall's public page does not show its widget id, so it is recorded here per page host.
# Any other page needs the widget's own embed link in the workbook.
_WIDGET_ID_BY_PAGE_HOST = {"baerumishall.no": "rYk5U1FtYNByMIMz2AoR"}


class StyledCalendarPayloadError(RuntimeError):
    """The StyledCalendar API response cannot be trusted as a complete event set."""


def styled_calendar_id(url: str) -> str:
    """Return the widget id for the configured page or embed link, or refuse to guess."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    widget_id = parts.fragment.strip("/") if host == _EMBED_HOST else _WIDGET_ID_BY_PAGE_HOST.get(host, "")
    if not widget_id:
        raise StyledCalendarPayloadError(
            f"No StyledCalendar widget is known for '{url}'. "
            f"Use the widget's embed link (https://{_EMBED_HOST}/#<id>) as the source URL."
        )
    return widget_id


__all__ = ["StyledCalendarPayloadError", "styled_calendar_id"]
