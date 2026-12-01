"""HTML formatter adapter wrapping HtmlExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters import formatter_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities


class HtmlFormatter:
    """Formatter that produces HTML pages from a SeasonPlan."""

    def __init__(self) -> None:
        self._exporter = HtmlExporter()
        self._adapter_id = "html-formatter"

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to HTML and return FormatterResult with main HTML content."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()

        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            html_path = tmpdir_path / "season_plan.html"

            self._exporter.export(
                plan,
                str(html_path),
                output_files=context.output_files,
                pipeline_meta=context.pipeline_meta,
                round_length_for_age_group=context.round_length_for_age_group,
                ice_time_for_age_group=context.ice_time_for_age_group,
                age_groups=context.season_metadata.get("age_groups") if context.season_metadata else None,
                calendars_path=context.calendars_path,
                input_html_path=context.input_html_path,
                manual_schedule_path=context.manual_schedule_path,
                changes_path=context.changes_path,
                history_url=context.history_url,
            )
            content = html_path.read_bytes()

        return FormatterResult(
            format=Format.HTML,
            content=content,
            mime_type="text/html",
            file_name="season_plan.html",
        )

    def format_report(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to HTML report and return FormatterResult with report HTML content."""
        # The HtmlExporter writes both season_plan.html and season_plan_report.html
        # We need to capture both. For now, just return the main HTML.
        return self.format(plan, **kwargs)

    def capabilities(self) -> PortCapabilities:
        return formatter_capabilities(self._adapter_id)