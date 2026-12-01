"""Tests for ZIP destination adapter and self-contained bundle."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from tournament_scheduler.application.destinations import ZipDestination, create_zip_bundle
from tournament_scheduler.application.ports.destinations import DestinationKind, WriteArtifact
from tournament_scheduler.application.destinations.zip_destination import ZipWriteOptions


HTML_CONTENT = b"<html>test</html>"
HTML_HASH = hashlib.sha256(HTML_CONTENT).hexdigest()
XLSX_CONTENT = b"xlsx content"
XLSX_HASH = hashlib.sha256(XLSX_CONTENT).hexdigest()


def test_zip_destination_creates_bundle(tmp_path: Path) -> None:
    """ZIP destination creates a valid ZIP file with all artifacts."""
    dest = ZipDestination(base_dir=tmp_path)
    artifacts = (
        WriteArtifact(
            name="season_plan.html",
            media_type="text/html",
            sha256=HTML_HASH,
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
        WriteArtifact(
            name="season_plan.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            sha256=XLSX_HASH,
            size_bytes=len(XLSX_CONTENT),
            content=XLSX_CONTENT,
        ),
    )

    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(tmp_path / "bundle.zip"),
    )

    assert result.success is True
    assert len(result.artifacts_written) >= 2
    assert len(result.failed_artifacts) == 0
    assert (tmp_path / "bundle.zip").exists()

    # Verify ZIP contents
    with zipfile.ZipFile(tmp_path / "bundle.zip", "r") as zf:
        names = zf.namelist()
        assert "season_plan.html" in names
        assert "season_plan.xlsx" in names
        assert "README.md" in names  # README should be included
        html_content = zf.read("season_plan.html")
        assert html_content == HTML_CONTENT


def test_zip_destination_parity_check(tmp_path: Path) -> None:
    """ZIP destination verifies content parity."""
    dest = ZipDestination(base_dir=tmp_path)
    # Wrong hash should fail parity check
    artifacts = (
        WriteArtifact(
            name="test.html",
            media_type="text/html",
            sha256="wrong_hash",
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
    )

    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(tmp_path / "bundle.zip"),
        options=ZipWriteOptions(parity_check=True),
    )

    # Parity check should fail
    assert "test.html" in result.failed_artifacts


def test_zip_destination_dry_run(tmp_path: Path) -> None:
    """ZIP destination dry run doesn't create files."""
    dest = ZipDestination(base_dir=tmp_path)
    artifacts = (
        WriteArtifact(
            name="test.html",
            media_type="text/html",
            sha256=HTML_HASH,
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
    )

    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(tmp_path / "bundle.zip"),
        options=ZipWriteOptions(dry_run=True),
    )

    assert result.success is True
    assert not (tmp_path / "bundle.zip").exists()


def test_zip_destination_readme_norwegian(tmp_path: Path) -> None:
    """ZIP destination includes Norwegian README by default."""
    dest = ZipDestination(base_dir=tmp_path)
    artifacts = (
        WriteArtifact(
            name="sesjonplan.html",
            media_type="text/html",
            sha256=HTML_HASH,
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
    )

    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(tmp_path / "bundle.zip"),
        options=ZipWriteOptions(locale="nb-NO"),
    )

    with zipfile.ZipFile(tmp_path / "bundle.zip", "r") as zf:
        readme = zf.read("README.md").decode("utf-8")
        assert "Sesongplan-pakke" in readme
        assert "manuell deling" in readme


def test_zip_destination_readme_english(tmp_path: Path) -> None:
    """ZIP destination includes English README when locale is en-US."""
    dest = ZipDestination(base_dir=tmp_path)
    artifacts = (
        WriteArtifact(
            name="season_plan.html",
            media_type="text/html",
            sha256=HTML_HASH,
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
    )

    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(tmp_path / "bundle.zip"),
        options=ZipWriteOptions(locale="en-US"),
    )

    with zipfile.ZipFile(tmp_path / "bundle.zip", "r") as zf:
        readme = zf.read("README.md").decode("utf-8")
        assert "Season Plan Bundle" in readme
        assert "shared manually" in readme


def test_create_zip_bundle_convenience(tmp_path: Path) -> None:
    """Convenience function creates ZIP bundle correctly."""
    artifacts = {
        "season_plan.html": HTML_CONTENT,
        "season_plan.xlsx": XLSX_CONTENT,
    }
    output_path = tmp_path / "bundle.zip"

    result = create_zip_bundle(artifacts, output_path, locale="nb-NO")

    assert result == output_path
    assert output_path.exists()

    with zipfile.ZipFile(output_path, "r") as zf:
        names = zf.namelist()
        assert "season_plan.html" in names
        assert "season_plan.xlsx" in names
        assert "README.md" in names


def test_zip_destination_atomic_write(tmp_path: Path) -> None:
    """ZIP destination uses atomic write (temp file + replace)."""
    dest = ZipDestination(base_dir=tmp_path)
    artifacts = (
        WriteArtifact(
            name="test.html",
            media_type="text/html",
            sha256=HTML_HASH,
            size_bytes=len(HTML_CONTENT),
            content=HTML_CONTENT,
        ),
    )

    target = tmp_path / "bundle.zip"
    result = dest.write(
        artifacts,
        destination=DestinationKind.ZIP,
        target=str(target),
        options=ZipWriteOptions(atomic=True),
    )

    assert result.success is True
    assert target.exists()
    # No temp file should remain
    temp_files = list(tmp_path.glob("*.tmp*"))
    assert len(temp_files) == 0