"""Real facade exports in a Git-free directory, compared with legacy exporters."""

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re
from typing import TypedDict, cast

import openpyxl
import pytest
from icalendar import Calendar

from tournament_scheduler.application.export.orchestrator import ExportOrchestrator, FormatterConfig
from tournament_scheduler.application.export.bundle import PrivacyClassification
from tournament_scheduler.application.formatters import CsvFormatter, IcsFormatter, SpondFormatter
from tournament_scheduler.application.ports.common import PortCapabilities, PortError, PortErrorCode
from tournament_scheduler.application.ports.destinations import DestinationKind, WriteResult
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.csv.csv_exporter import CsvExporter
from tournament_scheduler.excel.plan_exporter import SeasonPlanExporter
from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.ical.ical_exporter import ICalExporter
from tournament_scheduler.models import Game, SeasonPlan, Team, Tournament
from tournament_scheduler.spond import SpondExporter


class _Identity(TypedDict):
    canonical_revision: str
    canonical_season: str
    export_fingerprint: str


IDENTITY: _Identity = {
    "canonical_revision": "revision-for-test",
    "canonical_season": "2026-2027",
    "export_fingerprint": "fingerprint-for-test",
}


@pytest.fixture
def plan():
    teams = [Team(club="Vålerenga", label="Vålerenga blå", age_group="U10"),
             Team(club="Tønsberg", label="Tønsberg rød", age_group="U10")]
    return SeasonPlan(
        tournaments=[Tournament(
            id="rvv-boundary", date=date(2026, 10, 10), arena="Løren ishall",
            age_group="U10", teams=teams, games=[Game(home=teams[0], away=teams[1])],
            host_club="Vålerenga", start_time="09:30",
        )],
        start_date=date(2026, 9, 1), end_date=date(2027, 3, 31),
    )


def _workbook(path):
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        return {sheet.title: list(sheet.values) for sheet in workbook}
    finally:
        workbook.close()


def _html_tournaments(path):
    match = re.search(r"const TOURNAMENTS = (.*);", path.read_text())
    assert match is not None
    return json.loads(match.group(1))


def test_all_formats_match_established_exporters_in_git_free_directory(tmp_path, monkeypatch, plan):
    monkeypatch.chdir(tmp_path)
    assert not (tmp_path / ".git").exists()
    before = deepcopy(plan)
    output = tmp_path / "Eksport – øæå"
    result = ExportOrchestrator().export_to_local(plan, output, **IDENTITY)
    assert result.success
    assert result.bundle is not None
    assert result.bundle.canonical_revision == IDENTITY["canonical_revision"]
    assert result.bundle.export_fingerprint == IDENTITY["export_fingerprint"]
    assert len(result.bundle.artifacts) == 7
    assert {artifact.name for artifact in result.bundle.artifacts} == {p.name for p in output.iterdir()}
    for delivery in result.destination_results.values():
        assert not delivery.failed_artifacts
        assert len(delivery.artifacts_written) == 7

    legacy = tmp_path / "legacy"
    legacy.mkdir()
    # Compare cell values, not ZIP timestamps or workbook serialization details.
    metadata = {key: str(value) for key, value in IDENTITY.items()}
    SeasonPlanExporter().export(plan, str(legacy / "plan.xlsx"), season_metadata=metadata)
    assert _workbook(output / "season_plan.xlsx") == _workbook(legacy / "plan.xlsx")
    cells = repr(_workbook(output / "season_plan.xlsx"))
    assert "Vålerenga blå" in cells and "Tønsberg rød" in cells
    assert IDENTITY["canonical_revision"] in cells

    csv_paths = CsvExporter().export(plan, legacy / "plan.csv")
    for actual, expected in zip(("season_plan.csv", "season_plan_overview.csv"), csv_paths):
        assert (output / actual).read_bytes() == Path(expected).read_bytes()
    assert "Vålerenga blå" in (output / "season_plan.csv").read_text(encoding="utf-8-sig")

    ICalExporter().export_tournament_summary(plan, str(legacy / "plan.ics"))
    actual_events = Calendar.from_ical((output / "season_plan.ics").read_bytes()).walk("VEVENT")
    expected_events = Calendar.from_ical((legacy / "plan.ics").read_bytes()).walk("VEVENT")
    assert len(actual_events) == len(expected_events) == 1
    for actual, expected in zip(actual_events, expected_events):
        for key in ("SUMMARY", "LOCATION", "DTSTART", "DTEND", "DESCRIPTION"):
            assert actual.get(key) == expected.get(key)
        assert str(actual["LOCATION"]) == "Løren ishall"

    spond = SpondExporter()
    spond.export(plan, str(legacy / "spond.xlsx"), season_metadata=metadata)
    spond.export_public_schedule_attachment(plan, str(legacy / "games.xlsx"))
    assert _workbook(output / "season_plan_spond.xlsx") == _workbook(legacy / "spond.xlsx")
    assert _workbook(output / "season_plan_spond_games.xlsx") == _workbook(legacy / "games.xlsx")

    HtmlExporter().export(plan, str(legacy / "plan.html"))
    html_tournaments = _html_tournaments(output / "season_plan.html")
    assert html_tournaments == _html_tournaments(legacy / "plan.html")
    assert len(html_tournaments) == 1
    assert "Løren ishall" in repr(html_tournaments)
    assert "Vålerenga blå" in repr(html_tournaments)
    assert plan == before


def test_real_spond_norwegian_filename(tmp_path, plan):
    orchestrator = ExportOrchestrator(formatters=[FormatterConfig(
        SpondFormatter(), Format.SPOND, extra_kwargs={"club": "Vålerenga"},
    )])
    result = orchestrator.export_to_local(plan, tmp_path, formats=(Format.SPOND,), **IDENTITY)
    assert result.success
    workbook = tmp_path / "season_plan_spond_Vålerenga.xlsx"
    assert workbook.exists()
    assert "Løren ishall" in repr(_workbook(workbook))


def test_formatter_failure_does_not_change_plan_or_existing_output(tmp_path, plan):
    class FailingFormatter:
        def format(self, plan, **kwargs):
            raise ValueError("injected formatting failure")

    before = deepcopy(plan)
    sentinel = tmp_path / "existing.txt"
    sentinel.write_bytes(b"preserve existing export")
    orchestrator = ExportOrchestrator(formatters=[FormatterConfig(FailingFormatter(), Format.XLSX)])
    with pytest.raises(RuntimeError, match="injected formatting failure"):
        orchestrator.export_to_local(plan, tmp_path, formats=(Format.XLSX,), **IDENTITY)
    assert plan == before
    assert list(tmp_path.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"preserve existing export"


def test_destination_failure_is_reported_without_changing_plan(tmp_path, plan):
    before = deepcopy(plan)
    # A real filesystem obstruction fails each artifact, without mocking delivery.
    blocked = tmp_path / "season_plan.csv"
    blocked.mkdir()
    result = ExportOrchestrator().export_to_local(plan, tmp_path, formats=(Format.CSV,), **IDENTITY)
    assert not result.success
    assert any("season_plan.csv" in delivery.failed_artifacts for delivery in result.destination_results.values())
    assert blocked.is_dir()
    assert {path.name for path in tmp_path.iterdir()} == {"season_plan.csv", "season_plan_overview.csv"}  # no temp files
    assert plan == before


class _Recorder:
    """A public destination that records what it was given."""

    def __init__(self, error: PortError | None = None) -> None:
        self.received: list[str] = []
        self.error = error

    def capabilities(self):
        return PortCapabilities(adapter_id="recorder")

    def write(self, artifacts, *, destination, target, options=None):
        if self.error:
            raise self.error
        self.received = [artifact.name for artifact in artifacts]
        return WriteResult(destination=destination, target=target, artifacts_written=tuple(self.received), failed_artifacts=())


class _Publication(TypedDict):
    verification_status: str
    parity_passed: bool
    authorized_by: str
    authorization_ref: str


READY: _Publication = {
    "verification_status": "verified",
    "parity_passed": True,
    "authorized_by": "operator",
    "authorization_ref": "approval-1",
}


def _publish(plan, output, pages, *, privacy=PrivacyClassification.PUBLIC, formatters=None, **changes):
    orchestrator = ExportOrchestrator(formatters=formatters, destinations={DestinationKind.GITHUB_PAGES: pages})
    ready = cast(_Publication, {**READY, **changes})
    return orchestrator.export(
        plan, output, github_pages=True, github_repo="repo", formats=(Format.CSV, Format.ICS), privacy=privacy, **IDENTITY, **ready
    )


def test_one_export_is_delivered_locally_and_publicly(tmp_path, plan):
    pages = _Recorder()
    results = _publish(plan, tmp_path / "out", pages)
    assert {name: result.success for name, result in results.items()} == {"local": True, "github_pages": True}
    assert set(pages.received) == {path.name for path in (tmp_path / "out").iterdir()}


@pytest.mark.parametrize(
    "changes",
    [
        {"authorized_by": ""},
        {"authorization_ref": ""},
        {"verification_status": "partial"},
        {"parity_passed": False},
        {"privacy": PrivacyClassification.INTERNAL},
    ],
)
def test_public_delivery_is_refused_before_anything_is_written(tmp_path, plan, changes):
    pages = _Recorder()
    with pytest.raises(PortError):
        _publish(plan, tmp_path / "out", pages, **changes)
    assert pages.received == []
    assert not (tmp_path / "out").exists()


def test_only_public_artifacts_reach_a_public_destination(tmp_path, plan):
    pages = _Recorder()
    formatters = [
        FormatterConfig(CsvFormatter(), Format.CSV),
        FormatterConfig(IcsFormatter(), Format.ICS, privacy=PrivacyClassification.INTERNAL),
    ]
    results = _publish(plan, tmp_path / "out", pages, formatters=formatters)
    assert results["github_pages"].success
    assert (tmp_path / "out" / "season_plan.ics").exists()
    assert set(pages.received) == {"season_plan.csv", "season_plan_overview.csv"}


def test_nothing_is_published_when_the_local_export_failed(tmp_path, plan):
    (tmp_path / "season_plan.csv").mkdir()
    pages = _Recorder()
    results = _publish(plan, tmp_path, pages)
    assert not results["local"].success
    assert not results["github_pages"].success and results["github_pages"].errors
    assert pages.received == []


def test_a_refusing_public_destination_is_reported_and_keeps_the_local_export(tmp_path, plan):
    results = _publish(plan, tmp_path / "out", _Recorder(PortError(PortErrorCode.REVISION_CONFLICT, "stale")))
    assert results["local"].success
    assert not results["github_pages"].success
    assert results["github_pages"].errors == ["stale"]
    assert (tmp_path / "out" / "season_plan.csv").exists()
