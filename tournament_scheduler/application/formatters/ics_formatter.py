"""ICS formatter adapter wrapping ICalExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.ical.ical_exporter import ICalExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters.capabilities import ics_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities
from tournament_scheduler.application.formatters.filenames import get_localized_filename, parse_locale


class IcsFormatter:
    """Formatter that produces ICS calendar from a SeasonPlan."""

    def __init__(self, locale: str = "nb-NO") -> None:
        self._adapter_id = "ics-formatter"
        self._locale = parse_locale(locale)

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to ICS and return FormatterResult with calendar content."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        exporter = ICalExporter(
            round_length_for_age_group=context.round_length_for_age_group,
            ice_time_for_age_group=context.ice_time_for_age_group,
        )

        with tempfile.NamedTemporaryFile(suffix=".ics", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            exporter.export_tournament_summary(plan, str(tmp_path))
            content = tmp_path.read_bytes()
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        return FormatterResult(
            format=Format.ICS,
            content=content,
            mime_type="text/calendar",
            file_name=get_localized_filename(Format.ICS, locale),
        )

    def capabilities(self) -> PortCapabilities:
        return ics_capabilities(self._adapter_id)