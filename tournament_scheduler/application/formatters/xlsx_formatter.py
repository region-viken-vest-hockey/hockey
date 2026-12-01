"""XLSX formatter adapter wrapping SeasonPlanExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.excel.plan_exporter import SeasonPlanExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters.capabilities import xlsx_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities
from tournament_scheduler.application.formatters.filenames import get_localized_filename, parse_locale


class XlsxFormatter:
    """Formatter that produces XLSX workbook from a SeasonPlan."""

    def __init__(self, locale: str = "nb-NO") -> None:
        self._exporter = SeasonPlanExporter()
        self._adapter_id = "xlsx-formatter"
        self._locale = parse_locale(locale)

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to XLSX and return FormatterResult with file content."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            self._exporter.export(
                plan,
                str(tmp_path),
                rules_report=context.season_metadata.get("rules_report") if context.season_metadata else None,
                round_length_for_age_group=context.round_length_for_age_group,
                ice_time_for_age_group=context.ice_time_for_age_group,
                decision_status=context.decision_status,
                season_metadata=context.season_metadata,
            )
            content = tmp_path.read_bytes()
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        return FormatterResult(
            format=Format.XLSX,
            content=content,
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_name=get_localized_filename(Format.XLSX, locale),
        )

    def capabilities(self) -> PortCapabilities:
        return xlsx_capabilities(self._adapter_id)