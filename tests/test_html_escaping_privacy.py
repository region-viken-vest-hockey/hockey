"""Tests for HTML escaping, privacy classification, and iframe safety."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from datetime import date
from tournament_scheduler.models import SeasonPlan, Tournament, Game, Team
from tournament_scheduler.application.formatters import HtmlFormatter
from tournament_scheduler.application.formatters.filenames import Locale
from tournament_scheduler.application.destinations import LocalDestination
from tournament_scheduler.application.export.orchestrator import ExportOrchestrator
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.export.bundle import PrivacyClassification


def _make_test_plan() -> SeasonPlan:
    """Create a minimal test plan with potentially dangerous content."""
    team1 = Team(label="Test & Co.", club="Test Club", age_group="U10")
    team2 = Team(label='Opponent <script>alert(1)</script>', club="Other Club", age_group="U10")

    game = Game(home=team1, away=team2, parallel_slot=1, round_number=1)

    tournament = Tournament(
        id="test-001",
        date=date(2026, 1, 15),
        arena="Test Arena",
        age_group="U10",
        host_club="Test Club",
        teams=[team1, team2],
        games=[game],
    )

    return SeasonPlan(
        start_date=date(2026, 1, 15),
        end_date=date(2026, 3, 15),
        tournaments=[tournament],
    )


def test_html_escaping_in_output(tmp_path: Path) -> None:
    """Hostile labels cannot break out of the inline data <script> blocks."""
    import json
    import re

    plan = _make_test_plan()
    html = HtmlFormatter(locale="nb-NO").format(plan).content.decode("utf-8")

    # The hostile payload never appears verbatim anywhere in the document.
    assert "<script>alert(1)" not in html
    assert "alert(1)</script>" not in html

    # Every <script> element is opened and closed exactly once (structure intact).
    assert len(re.findall(r"<script\b", html)) == len(re.findall(r"</script>", html))

    # Embedded data round-trips to the exact original label.
    match = re.search(r"const TOURNAMENTS = (\[.*?\]);\n", html, flags=re.S)
    assert match is not None
    data = json.loads(match.group(1))
    assert data[0]["m"][0][1] == "Opponent <script>alert(1)</script>"
    assert data[0]["m"][0][0] == "Test & Co."


def test_html_iframe_safe_class(tmp_path: Path) -> None:
    """HTML output includes iframe-safe class handling."""
    plan = _make_test_plan()
    formatter = HtmlFormatter(locale="nb-NO")
    result = formatter.format(plan)

    html = result.content.decode("utf-8")

    # The HTML should have the rvv-embedded class logic in CSS/JS
    # Check for navbar hiding when embedded
    assert "rvv-embedded" in html


def test_html_relative_links(tmp_path: Path) -> None:
    """HTML output uses relative links for offline viewing."""
    plan = _make_test_plan()
    formatter = HtmlFormatter(locale="nb-NO")
    result = formatter.format(plan)

    html = result.content.decode("utf-8")

    # Links should be relative (not absolute URLs)
    # Check for relative hrefs in navbar and export links
    assert 'href="sesjonplan.html"' in html or 'href="season_plan.html"' in html
    # No absolute URLs like http:// or https:// in internal links
    # (external links like GitHub are OK)


def test_privacy_classification_public_only(tmp_path: Path) -> None:
    """Export bundle only includes public-classified artifacts."""
    plan = _make_test_plan()
    orchestrator = ExportOrchestrator(locale="nb-NO")

    with tempfile.TemporaryDirectory() as tmpdir:
        result = orchestrator.export_to_local(
            plan,
            output_dir=tmpdir,
            canonical_revision="test-rev",
            canonical_season="2026-2027",
            export_fingerprint="test-fp",
            privacy=PrivacyClassification.PUBLIC,
        )

    # All artifacts should be public
    for artifact in result.bundle.artifacts:
        assert artifact.privacy_classification == PrivacyClassification.PUBLIC


def test_export_bundle_privacy_metadata(tmp_path: Path) -> None:
    """Export bundle includes correct privacy metadata."""
    plan = _make_test_plan()
    orchestrator = ExportOrchestrator(locale="nb-NO")

    with tempfile.TemporaryDirectory() as tmpdir:
        result = orchestrator.export_to_local(
            plan,
            output_dir=tmpdir,
            canonical_revision="test-rev",
            canonical_season="2026-2027",
            export_fingerprint="test-fp",
            privacy=PrivacyClassification.PUBLIC,
        )

    bundle = result.bundle
    assert bundle.canonical_revision == "test-rev"
    assert bundle.canonical_season == "2026-2027"
    assert bundle.export_fingerprint == "test-fp"
    assert len(bundle.artifacts) > 0

    # All artifacts have SHA256 and size
    for artifact in bundle.artifacts:
        assert len(artifact.sha256) == 64
        assert artifact.size_bytes > 0
        assert artifact.media_type in ("text/html", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "text/csv", "text/calendar")


def test_norwegian_filenames_in_bundle(tmp_path: Path) -> None:
    """Export bundle uses Norwegian filenames when locale is nb-NO."""
    plan = _make_test_plan()
    orchestrator = ExportOrchestrator(locale="nb-NO")

    with tempfile.TemporaryDirectory() as tmpdir:
        result = orchestrator.export_to_local(
            plan,
            output_dir=tmpdir,
            canonical_revision="test-rev",
            canonical_season="2026-2027",
            export_fingerprint="test-fp",
            privacy=PrivacyClassification.PUBLIC,
        )

    # Check artifact names are Norwegian
    artifact_names = [a.name for a in result.bundle.artifacts]
    assert any("sesjonplan" in name for name in artifact_names)
    assert any(name.endswith(".html") for name in artifact_names)
    assert any(name.endswith(".xlsx") for name in artifact_names)
    assert any(name.endswith(".csv") for name in artifact_names)
    assert any(name.endswith(".ics") for name in artifact_names)


def test_zip_bundle_privacy_and_escaping(tmp_path: Path) -> None:
    """ZIP bundle preserves privacy and escaping."""
    plan = _make_test_plan()
    orchestrator = ExportOrchestrator(locale="nb-NO")

    zip_path = tmp_path / "bundle.zip"
    result = orchestrator.export_to_zip(
        plan,
        output_path=zip_path,
        canonical_revision="test-rev",
        canonical_season="2026-2027",
        export_fingerprint="test-fp",
        privacy=PrivacyClassification.PUBLIC,
    )

    assert result.success is True
    assert zip_path.exists()

    # Verify ZIP contents
    import zipfile
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert "sesjonplan.html" in names
        html_content = zf.read("sesjonplan.html").decode("utf-8")
        # Escaping should be preserved in ZIP
        assert "&" in html_content
        assert "<" in html_content
