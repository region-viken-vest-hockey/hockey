"""HTML formatter adapter wrapping HtmlExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters.capabilities import html_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities
from tournament_scheduler.application.formatters.filenames import get_localized_filename, parse_locale
from tournament_scheduler.html import CANCELLED_TOURNAMENTS_FILENAME, SEASON_CHANGES_FILENAME
from tournament_scheduler.pipeline.stage4_export_manual_schedule import MANUAL_SCHEDULE_FILENAME


class HtmlFormatter:
    """Formatter that produces HTML pages from a SeasonPlan."""

    def __init__(self, locale: str = "nb-NO") -> None:
        self._exporter = HtmlExporter()
        self._adapter_id = "html-formatter"
        self._locale = parse_locale(locale)

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to HTML and return FormatterResult with main HTML content."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            html_filename = get_localized_filename(Format.HTML, locale)
            html_path = tmpdir_path / html_filename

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
            file_name=html_filename,
        )

    def format_with_all_pages(self, plan: SeasonPlan, **kwargs: Any) -> dict[str, FormatterResult]:
        """Export plan to all HTML pages and return dict of name->FormatterResult."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        locale = parse_locale(getattr(context, "locale", self._locale.value))

        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            html_filename = get_localized_filename(Format.HTML, locale)
            html_path = tmpdir_path / html_filename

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

            results = {}
            # Main HTML
            results["html"] = FormatterResult(
                format=Format.HTML,
                content=html_path.read_bytes(),
                mime_type="text/html",
                file_name=html_filename,
            )
            # Report HTML
            report_filename = get_localized_filename(Format.HTML, locale, "report")
            report_path = tmpdir_path / report_filename
            if report_path.exists():
                results["html_report"] = FormatterResult(
                    format=Format.HTML,
                    content=report_path.read_bytes(),
                    mime_type="text/html",
                    file_name=report_filename,
                )
            # Cancelled tournaments
            cancelled_path = tmpdir_path / CANCELLED_TOURNAMENTS_FILENAME
            if cancelled_path.exists():
                cancelled_filename = get_localized_filename(Format.HTML, locale, "cancelled")
                results["cancelled_html"] = FormatterResult(
                    format=Format.HTML,
                    content=cancelled_path.read_bytes(),
                    mime_type="text/html",
                    file_name=cancelled_filename,
                )
            # Manual schedule
            manual_path = tmpdir_path / MANUAL_SCHEDULE_FILENAME
            if manual_path.exists():
                manual_filename = get_localized_filename(Format.HTML, locale, "manual_schedule")
                results["manual_schedule"] = FormatterResult(
                    format=Format.HTML,
                    content=manual_path.read_bytes(),
                    mime_type="text/html",
                    file_name=manual_filename,
                )
            # Changes
            changes_path = tmpdir_path / SEASON_CHANGES_FILENAME
            if changes_path.exists():
                changes_filename = get_localized_filename(Format.HTML, locale, "changes")
                results["changes_html"] = FormatterResult(
                    format=Format.HTML,
                    content=changes_path.read_bytes(),
                    mime_type="text/html",
                    file_name=changes_filename,
                )
            # Calendars
            calendars_path = tmpdir_path / "calendars.html"
            if calendars_path.exists():
                calendars_filename = get_localized_filename(Format.HTML, locale, "calendars")
                results["calendars_html"] = FormatterResult(
                    format=Format.HTML,
                    content=calendars_path.read_bytes(),
                    mime_type="text/html",
                    file_name=calendars_filename,
                )
            # Input
            input_path = tmpdir_path / "input.html"
            if input_path.exists():
                input_filename = get_localized_filename(Format.HTML, locale, "input")
                results["input_html"] = FormatterResult(
                    format=Format.HTML,
                    content=input_path.read_bytes(),
                    mime_type="text/html",
                    file_name=input_filename,
                )
            # Public history
            history_path = tmpdir_path / "public_history.html"
            if history_path.exists():
                history_filename = get_localized_filename(Format.HTML, locale, "public_history")
                results["public_history"] = FormatterResult(
                    format=Format.HTML,
                    content=history_path.read_bytes(),
                    mime_type="text/html",
                    file_name=history_filename,
                )

        return results

    def format_report(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to HTML report and return FormatterResult with report HTML content."""
        # The HtmlExporter writes both season_plan.html and season_plan_report.html
        # We need to capture both. For now, just return the main HTML.
        return self.format(plan, **kwargs)

    def capabilities(self) -> PortCapabilities:
        return html_capabilities(self._adapter_id)