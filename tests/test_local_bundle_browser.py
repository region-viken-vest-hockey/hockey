"""Runtime evidence: the unzipped bundle works offline inside a WordPress-style iframe (issue #985)."""

from __future__ import annotations

import json
import zipfile

import pytest

from tests.test_local_bundle_cli import _fresh_season, _run, _with_manifest

pytestmark = pytest.mark.integration


def test_unzipped_bundle_renders_offline_in_iframe(tmp_path, monkeypatch, capsys):
    sync_api = pytest.importorskip("playwright.sync_api")
    common = _fresh_season(tmp_path, monkeypatch)
    _with_manifest(monkeypatch)
    zip_path = tmp_path / "sesong.zip"
    rc, report = _run(common, capsys, "--bundle-zip", str(zip_path))
    assert rc == 0, report

    site = tmp_path / "wp" / "sesong"  # operator uploads the unzipped folder anywhere
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(site)
    host = tmp_path / "wp" / "side.html"
    host.write_text(
        '<!doctype html><title>WordPress</title><iframe id="f" src="sesong/sesjonplan.html" '
        'style="width:900px;height:900px;border:0"></iframe>',
        encoding="utf-8",
    )

    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # explicit unavailable-prerequisite skip, never a green no-op
            pytest.skip(f"chromium unavailable: {exc}")
        try:
            page = browser.new_page()
            requested, errors = [], []
            page.on("request", lambda r: requested.append(r.url))
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(host.as_uri())
            frame = page.frame_locator("#f")
            frame.locator("#timeline").wait_for(state="attached")
            inner = page.frames[1]
            inner.wait_for_load_state("load")
            assert inner.evaluate("document.documentElement.classList.contains('rvv-embedded')")
            assert inner.evaluate("window.self !== window.top")
            assert page.url == host.as_uri(), "the page must not navigate the parent frame"
            assert not errors, errors
            # Embedded mode hides the site chrome (the host page owns navigation) ...
            assert not frame.locator(".navbar").is_visible()
            # ... while the standalone page keeps stable relative navigation inside the bundle.
            solo = browser.new_page()
            solo.on("request", lambda r: requested.append(r.url))
            solo.goto((site / "sesjonplan.html").as_uri())
            link = solo.locator('.navbar a[href$="rapport.html"]').first
            href = link.get_attribute("href")
            assert (site / href).is_file()
            link.click()
            solo.wait_for_url(f"**/{href}")
            assert solo.locator("body").inner_text().strip()
            # Offline: nothing but file:// was ever requested.
            assert all(u.startswith(("file://", "about:", "data:")) for u in requested), requested
        finally:
            browser.close()
    json.dumps(report)
