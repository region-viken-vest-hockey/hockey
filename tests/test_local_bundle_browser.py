"""Required Chromium: actual canonical CLI -> sanitizer -> installed folder and ZIP.

All delivered HTML pages, schedule filters/expanded matches, dashboards, report
heatmap/travel/count tables and embedded views run with network blocked.
"""
from __future__ import annotations

import copy
import json
import zipfile

import pytest
from playwright.sync_api import sync_playwright

from tests import test_refresh_calendar_evidence as fixture
from tournament_scheduler.cli.rvv_cli import main

pytestmark = pytest.mark.integration
PAYLOAD = '<img src=x onerror="window.__pwned=1">'
BREAKOUT = '</script><script>window.__pwned=1</script>'


def _installed_bundle(tmp_path, monkeypatch):
    candidate = fixture._candidate()
    # Replace at the authoritative fixture input, before verification-problem
    # construction/promotion; no monkeypatching the renderer or sanitizer.
    replacements = {"Arena A": "Arena" + PAYLOAD, "A1": "Home" + BREAKOUT,
                    "B1": "Away" + PAYLOAD, "A": "Club" + PAYLOAD,
                    "B": 'Club\" autofocus onfocus=\"window.__pwned=1',
                    "C": "Skien", "C1": "Traveller" + PAYLOAD}

    def hostile(value):
        if isinstance(value, dict):
            return {k: hostile(v) for k, v in value.items()}
        if isinstance(value, list):
            return [hostile(v) for v in value]
        return replacements.get(value, value) if isinstance(value, str) else value

    candidate = hostile(candidate)
    cancelled = copy.deepcopy(candidate["tournaments"][0])
    cancelled.update(id="cancelled-" + PAYLOAD, date="2026-09-19", cancelled=True,
                     cancellation_reason="Reason" + BREAKOUT + PAYLOAD)
    travelling = copy.deepcopy(candidate["tournaments"][0])
    travelling.update(id="travel", date="2026-09-26", arena="Jar Isforum")
    candidate["tournaments"].extend([cancelled, travelling])
    monkeypatch.setattr(fixture, "_candidate", lambda: copy.deepcopy(candidate))
    root = fixture._promote(tmp_path)
    common = ["season", "export", "--season", "2026-2027", "--root", str(root),
              "--work-dir", str(tmp_path / ".pipeline")]
    assert main([*common, "--export-dir", str(tmp_path / "ordinary"), "--flat"]) == 0
    site, archive = tmp_path / "site", tmp_path / "site.zip"
    assert main([*common, "--bundle-dir", str(site), "--bundle-zip", str(archive)]) == 0
    with zipfile.ZipFile(archive) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == {
            p.relative_to(site).as_posix(): p.read_bytes() for p in site.rglob("*") if p.is_file()}
    manifest = json.loads((site / "bundle_manifest.json").read_text())
    assert manifest["privacy_review"]["verdict"] == "ok"
    return site


def _assert_safe(frame):
    assert frame.evaluate("window.__pwned === undefined"), "hostile data executed"
    assert frame.locator('img[onerror], img[src="x"], [autofocus]').count() == 0, "markup injected into DOM"


def _exercise(frame):
    if frame.locator("#timeline").count():
        if frame.locator("#filterUpcoming").count():
            frame.locator("#filterUpcoming").uncheck()
        frame.locator(".tournament-card").first.click()
        assert frame.locator(".tournament-card.expanded").count()
        assert "<img" in frame.locator("#timeline").inner_text()
        # Odd-roster bye HTML uses the installed builder. The canonical fixture
        # has even rosters; exercise that additional sink with hostile arguments.
        frame.evaluate("""label => {
            const probe = document.createElement('section');
            probe.id = 'bye-probe';
            probe.innerHTML = buildMatchHTML([], {'1': [label]});
            document.body.append(probe);
        }""", PAYLOAD)
        assert "<img" in frame.locator("#bye-probe").inner_text()
        _assert_safe(frame)
        for select in ("filterClub", "filterArena", "filterAge"):
            if frame.locator(f"#{select} option").count() < 2:
                continue
            value = frame.locator(f"#{select} option").nth(1).get_attribute("value")
            frame.locator(f"#{select}").select_option(value)
            _assert_safe(frame)
            frame.locator("#filterClear").click()
            if frame.locator("#filterUpcoming").count():
                frame.locator("#filterUpcoming").uncheck()
        if frame.locator("#filterSearch").count():
            frame.locator("#filterSearch").fill("<img")
            assert frame.locator(".tournament-card").count()
            frame.locator("#filterClear").click()
    if frame.locator("#teamTravelBody").count():
        assert "Traveller<img" in frame.locator("#teamTravelBody").inner_text()
        assert frame.locator("#teamTravelBody .travel-icon").count(), "furthest-traveller HTML sink must execute"
    if frame.locator("#heatmapBody").count():
        assert frame.locator("#heatmapBody tr").count(), "heatmap sink must execute"
    for table in ("teamTravelBody", "teamGameCountsBody", "clubSummaryBody"):
        if frame.locator(f"#{table}").count():
            assert frame.locator(f"#{table} tr").count(), f"{table} sink must execute"
    if frame.locator("#themeToggle").is_visible():
        frame.locator("#themeToggle").click()
    _assert_safe(frame)


def test_installed_hostile_bundle_all_pages_standalone_and_iframe_offline(tmp_path, monkeypatch):
    site = _installed_bundle(tmp_path, monkeypatch)
    with sync_playwright() as pw:
        # No skip: missing browser/Playwright is a failing prerequisite for this security evidence.
        browser = pw.chromium.launch()
        context = browser.new_context()
        requested, errors, dialogs = [], [], []

        def gate(route):
            requested.append(route.request.url)
            route.continue_() if route.request.url.startswith(("file://", "data:")) else route.abort()

        context.route("**/*", gate)
        for page_path in sorted(site.glob("*.html")):
            for embedded in (False, True):
                page = context.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
                if embedded:
                    host = tmp_path / "host.html"
                    host.write_text(f'<iframe id="f" src="site/{page_path.name}" style="width:1200px;height:1200px"></iframe>')
                    page.goto(host.as_uri())
                    frame = page.frames[-1]
                else:
                    page.goto(page_path.as_uri())
                    frame = page.main_frame
                frame.wait_for_load_state("load")
                _exercise(frame)
                # Navigation targets must resolve to installed files, not private artifacts.
                for href in frame.locator("a[href]").evaluate_all("xs => xs.map(x => x.getAttribute('href'))"):
                    if href and not href.startswith(("#", "https:", "http:", "mailto:", "tel:")):
                        assert (site / href.split("#")[0]).is_file(), href
                page.close()
        assert not errors and not dialogs
        assert all(u.startswith(("file://", "data:", "about:")) for u in requested), requested
        browser.close()
