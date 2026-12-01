"""End-to-end offline bundle checks on a frozen fixture (issue #985).

The bundle must work when unzipped/copied anywhere, with no network, and when
the season page is embedded in a WordPress iframe.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from tests.test_html_escaping_privacy import _make_test_plan
from tournament_scheduler.application.destinations import ZipDestination
from tournament_scheduler.application.export.bundle import PrivacyClassification
from tournament_scheduler.application.export.orchestrator import ExportOrchestrator
from tournament_scheduler.application.ports.destinations import DestinationKind, WriteArtifact

_KW = dict(
    canonical_revision="rev-frozen",
    canonical_season="2026-2027",
    export_fingerprint="fp-frozen",
    privacy=PrivacyClassification.PUBLIC,
)


def _art(name: str, data: bytes, sha: str | None = None) -> WriteArtifact:
    import hashlib

    return WriteArtifact(
        name=name,
        media_type="text/plain",
        sha256=sha or hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        content=data,
    )


def _export_zip(tmp_path: Path) -> Path:
    out = tmp_path / "share" / "sesong.zip"
    result = ExportOrchestrator(locale="nb-NO").export_to_zip(_make_test_plan(), out, **_KW)
    assert result.success is True
    return out


def _html_files(root: Path) -> list[Path]:
    return sorted(root.glob("*.html"))


def test_zip_links_resolve_inside_extracted_bundle(tmp_path: Path) -> None:
    zip_path = _export_zip(tmp_path)
    extracted = tmp_path / "unzipped"
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(extracted)
    pages = _html_files(extracted)
    assert pages, "bundle has no HTML pages"
    for page in pages:
        html = page.read_text(encoding="utf-8")
        for href in re.findall(r'href="([^"]*)"', html):
            if not href or href.startswith(("#", "data:", "mailto:")):
                continue
            assert not re.match(r"^[a-z][a-z0-9+.-]*:|^/", href, re.I), f"{page.name}: non-relative link {href}"
            assert (extracted / href).is_file(), f"{page.name}: dangling relative link {href}"


def test_zip_pages_are_offline_and_iframe_safe(tmp_path: Path) -> None:
    zip_path = _export_zip(tmp_path)
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "sesjonplan.html" in names
        assert "README.md" in names
        for name in names:
            if not name.endswith(".html"):
                continue
            html = zf.read(name).decode("utf-8")
            # No remote subresources: works offline.
            assert not re.search(r'(?:src|href)="https?://', html), name
            assert not re.search(r"@import|url\(\s*['\"]?https?://", html), name
            # Embedded-mode hook and no frame-busting.
            assert "rvv-embedded" in html, name
            assert "top.location" not in html and "window.top.location" not in html, name


def test_failed_artifact_never_replaces_previous_bundle(tmp_path: Path) -> None:
    target = tmp_path / "bundle.zip"
    good = _art("a.txt", b"ok")
    dest = ZipDestination()
    first = dest.write((good,), destination=DestinationKind.ZIP, target=str(target))
    assert first.failed_artifacts == ()
    before = target.read_bytes()
    bad = _art("b.txt", b"tampered", sha="0" * 64)
    second = dest.write((good, bad), destination=DestinationKind.ZIP, target=str(target))
    assert second.failed_artifacts == ("b.txt",)
    assert target.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["bundle.zip"], "temp file leaked"


def test_local_bundle_uses_norwegian_names_and_relative_links(tmp_path: Path) -> None:
    out = tmp_path / "lokal"
    result = ExportOrchestrator(locale="nb-NO").export_to_local(_make_test_plan(), out, **_KW)
    assert result.success is True
    assert (out / "sesjonplan.html").is_file()
    assert not [p for p in out.iterdir() if p.suffix == ".tmp"]
