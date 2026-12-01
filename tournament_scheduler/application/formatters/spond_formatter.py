"""Spond formatter adapter wrapping SpondExporter."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.spond.spond_exporter import SpondExporter
from tournament_scheduler.application.ports.formats import Format, FormatterResult
from tournament_scheduler.application.formatters import formatter_capabilities
from tournament_scheduler.application.formatters.base import FormatterContext
from tournament_scheduler.application.ports.common import PortCapabilities


class SpondFormatter:
    """Formatter that produces Spond Excel workbooks from a SeasonPlan."""

    def __init__(self) -> None:
        self._adapter_id = "spond-formatter"

    def format(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export plan to Spond import workbook and return FormatterResult."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()

        exporter = SpondExporter()
        club = context.club

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            exporter.export(
                plan,
                str(tmp_path),
                club=club,
                round_length_for_age_group=context.round_length_for_age_group,
                ice_time_for_age_group=context.ice_time_for_age_group,
                season_metadata=context.season_metadata,
            )
            content = tmp_path.read_bytes()
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        return FormatterResult(
            format=Format.Spond,
            content=content,
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_name="season_plan_spond.xlsx" if club is None else f"season_plan_spond_{club}.xlsx",
        )

    def format_schedule_attachment(self, plan: SeasonPlan, **kwargs: Any) -> FormatterResult:
        """Export public-safe schedule attachment workbook."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()

        exporter = SpondExporter()
        club = context.club

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            exporter.export_public_schedule_attachment(
                plan,
                str(tmp_path),
                round_length_for_age_group=context.round_length_for_age_group,
                ice_time_for_age_group=context.ice_time_for_age_group,
            )
            content = tmp_path.read_bytes()
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        return FormatterResult(
            format=Format.Spond,
            content=content,
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_name="season_plan_spond_games.xlsx",
        )

    def format_per_club(self, plan: SeasonPlan, clubs: list[str], **kwargs: Any) -> dict[str, FormatterResult]:
        """Export one Spond workbook per club."""
        context = FormatterContext(**kwargs) if kwargs else FormatterContext()
        exporter = SpondExporter()
        results = {}

        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            written = exporter.export_for_clubs(
                plan,
                tmpdir_path,
                clubs=clubs,
                round_length_for_age_group=context.round_length_for_age_group,
                ice_time_for_age_group=context.ice_time_for_age_group,
            )
            for club, path in written.items():
                content = Path(path).read_bytes()
                results[club] = FormatterResult(
                    format=Format.Spond,
                    content=content,
                    mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    file_name=f"season_plan_spond_{club}.xlsx",
                )

        return results

    def capabilities(self) -> PortCapabilities:
        return formatter_capabilities(self._adapter_id)