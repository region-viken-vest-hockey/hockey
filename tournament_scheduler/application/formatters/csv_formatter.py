"""CSV formatter adapter wrapping CsvExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.csv.csv_exporter import CsvExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters.capabilities import csv_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities
from tournament_scheduler.application.formatters.filenames import get_localized_filename, parse_locale


class CsvFormatter:
    """Formatter that produces CSV files from a SeasonPlan."""

    def __init__(self, locale: str = "nb-NO") -> None:
        self._exporter = CsvExporter()
        self._adapter_id = "csv-formatter"
        self._locale = parse_locale(locale)

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to CSV and return FormatterResult with games CSV content."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        with tempfile.TemporaryDirectory() as tmpdir:
            games_path, overview_path = self._exporter.export(plan, Path(tmpdir) / "season_plan.csv")
            games_content = Path(games_path).read_bytes()
            overview_content = Path(overview_path).read_bytes()

        # Return games CSV as primary artifact; overview is secondary
        return FormatterResult(
            format=Format.CSV,
            content=games_content,
            mime_type="text/csv",
            file_name=get_localized_filename(Format.CSV, locale),
        )

    def format_with_overview(self, plan: SeasonPlan, **kwargs: Any) -> tuple[FormatterResult, FormatterResult]:
        """Export plan to CSV and return both games and overview results."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        with tempfile.TemporaryDirectory() as tmpdir:
            games_path, overview_path = self._exporter.export(plan, Path(tmpdir) / "season_plan.csv")
            games_content = Path(games_path).read_bytes()
            overview_content = Path(overview_path).read_bytes()

        games_result = FormatterResult(
            format=Format.CSV,
            content=games_content,
            mime_type="text/csv",
            file_name=get_localized_filename(Format.CSV, locale),
        )
        overview_result = FormatterResult(
            format=Format.CSV,
            content=overview_content,
            mime_type="text/csv",
            file_name=get_localized_filename(Format.CSV, locale, "overview"),
        )
        return games_result, overview_result

    def capabilities(self) -> PortCapabilities:
        return csv_capabilities(self._adapter_id)