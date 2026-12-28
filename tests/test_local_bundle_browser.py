"""Required Chromium: actual canonical CLI -> sanitizer -> installed folder and ZIP.

All delivered HTML pages, schedule filters/expanded matches, dashboards, report
heatmap/travel/count tables and embedded views run with network blocked.
"""

from __future__ import annotations

import copy
import json
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from playwright.sync_api import sync_playwright

from tests import test_refresh_calendar_evidence as fixture
from tournament_scheduler.cli.rvv_cli import main

pytestmark = pytest.mark.integration
PAYLOAD = '<img src=x onerror="window.__pwned=1">'
BREAKOUT = "</script><script>window.__pwned=1</script>"


def _installed_bundle(tmp_path, monkeypatch):
    candidate = fixture._candidate()
    # Replace at the authoritative fixture input, before verification-problem
    # construction/promotion; no monkeypatching the renderer or sanitizer.
    replacements = {
        "Arena A": "Arena" + PAYLOAD,
        "A1": "Home" + BREAKOUT,
        "B1": "Away" + PAYLOAD,
        "A": "Club" + PAYLOAD,
        "B": 'Club" autofocus onfocus="window.__pwned=1',
        "C": "Skien",
        "C1": "Traveller" + PAYLOAD,
    }

    def hostile(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: hostile(v) for k, v in value.items()}
        if isinstance(value, list):
            return [hostile(v) for v in value]
        return replacements.get(value, value) if isinstance(value, str) else value

    candidate = hostile(candidate)
    cancelled = copy.deepcopy(candidate["tournaments"][0])
    cancelled.update(
        id="cancelled-" + PAYLOAD, date="2026-09-19", cancelled=True, cancellation_reason="Reason" + BREAKOUT + PAYLOAD
    )
    travelling = copy.deepcopy(candidate["tournaments"][0])
    travelling.update(id="travel", date="2026-09-26", arena="Jar Isforum")
    filename_data = copy.deepcopy(candidate["tournaments"][0])
    filename_data.update(
        id="filename-data", date="2026-10-03", arena="season_plan.html", host_club="season_plan_report.html"
    )
    candidate["tournaments"].extend([cancelled, travelling, filename_data])
    monkeypatch.setattr(fixture, "_candidate", lambda: copy.deepcopy(candidate))
    root = fixture._promote(tmp_path)
    common = [
        "season",
        "export",
        "--season",
        "2026-2027",
        "--root",
        str(root),
        "--work-dir",
        str(tmp_path / ".pipeline"),
    ]
    assert main([*common, "--export-dir", str(tmp_path / "ordinary"), "--flat"]) == 0
    site, archive = tmp_path / "site", tmp_path / "site.zip"
    assert main([*common[:-2], "--bundle-dir", str(site), "--bundle-zip", str(archive)]) == 0
    with zipfile.ZipFile(archive) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == {
            p.relative_to(site).as_posix(): p.read_bytes() for p in site.rglob("*") if p.is_file()
        }
    manifest = json.loads((site / "bundle_manifest.json").read_text())
    assert manifest["privacy_review"]["verdict"] == "ok"
    expected = {"season_plan.html", "season_plan_report.html", "cancelled_tournaments.html", "manual_schedule.html"}
    assert expected <= manifest["renamed"].keys()
    return site, manifest["renamed"]


def _assert_safe(frame):
    assert frame.evaluate("window.__pwned === undefined"), "hostile data executed"
    assert frame.locator('img[onerror], img[src="x"], [autofocus]').count() == 0, "markup injected into DOM"


def _exercise(frame, original, embedded):
    schedule = original in {"season_plan.html", "cancelled_tournaments.html"}
    assert frame.locator("#timeline").count() == int(schedule)
    if schedule:
        if original == "season_plan.html":
            frame.locator(".filter-more > summary").click()
            frame.locator("#filterUpcoming").uncheck()
        else:
            assert frame.locator("#filterUpcoming").count() == 0
        frame.locator(".tournament-card").first.click()
        assert frame.locator(".tournament-card.expanded").count()
        assert "<img" in frame.locator("#timeline").inner_text()
        # Odd-roster bye HTML uses the installed builder. The canonical fixture
        # has even rosters; exercise that additional sink with hostile arguments.
        frame.evaluate(
            """label => {
            const probe = document.createElement('section');
            probe.id = 'bye-probe';
            probe.innerHTML = buildMatchHTML([], {'1': [label]});
            document.body.append(probe);
        }""",
            PAYLOAD,
        )
        assert "<img" in frame.locator("#bye-probe").inner_text()
        _assert_safe(frame)
        for select in ("filterClub", "filterArena", "filterAge") if original == "season_plan.html" else ():
            assert frame.locator(f"#{select} option").count() >= 2
            value = frame.locator(f"#{select} option").nth(1).get_attribute("value")
            frame.locator(f"#{select}").select_option(value)
            _assert_safe(frame)
            frame.locator("#filterClear").click()
            frame.locator("#filterUpcoming").uncheck()
        assert frame.locator("#filterSearch").count() == int(original == "season_plan.html")
        if original == "season_plan.html":
            frame.locator("#filterSearch").fill("<img")
            assert frame.locator(".tournament-card").count()
            frame.locator("#filterClear").click()
            assert frame.evaluate(
                "ALL_TOURNAMENTS.some(t => t.a === 'season_plan.html' && t.h === 'season_plan_report.html')"
            ), "season data must not be rewritten by localization"
    main_view = original == "season_plan.html"
    assert frame.locator("#heatmapBody").count() == int(main_view)
    if main_view:
        assert frame.locator("#heatmapBody tr").count(), "heatmap sink must execute"
    assert frame.locator("#reportOverview").count() == int(
        original in {"season_plan_report.html", "manual_schedule.html"}
    )
    for table in ("teamTravelBody", "teamGameCountsBody", "clubSummaryBody"):
        assert frame.locator(f"#{table}").count() == 0, "legacy tables are not emitted by canonical rendering"
    if main_view:
        # These IIFEs still ship in the installed shared script but their table
        # markup is no longer emitted. Probe their exact delivered source too,
        # without substituting a renderer or changing delivered files.
        frame.evaluate("""() => {
            for (const id of ['teamTravelBody', 'teamGameCountsBody', 'clubSummaryBody']) {
                const table = document.createElement('table');
                const body = document.createElement('tbody'); body.id = id;
                table.append(body); document.body.append(table);
            }
            const source = [...document.scripts].find(s => s.textContent.includes('// Render static club summary table')).textContent;
            const a = source.indexOf('// Render static club summary table');
            const b = source.indexOf('// --- Shared operational booking vocabulary');
            if (a < 0 || b <= a) throw new Error('legacy sink source missing');
            eval(source.slice(a, b));
        }""")
        for table in ("teamTravelBody", "teamGameCountsBody", "clubSummaryBody"):
            assert frame.locator(f"#{table} tr").count(), f"{table} sink must execute"
        assert "Traveller<img" in frame.locator("#teamTravelBody").inner_text()
        assert frame.locator("#teamTravelBody .travel-icon").count(), "furthest-traveller HTML sink must execute"
    assert frame.locator("#themeToggle").count() == 1
    theme_visible = not (embedded and original == "manual_schedule.html")
    assert frame.locator("#themeToggle").is_visible() == theme_visible
    if theme_visible:
        frame.locator("#themeToggle").click()
    _assert_safe(frame)


def test_installed_hostile_bundle_all_pages_standalone_and_iframe_offline(tmp_path, monkeypatch):
    site, names = _installed_bundle(tmp_path, monkeypatch)
    originals = {new: old for old, new in names.items()}
    host = tmp_path / "host.html"
    with sync_playwright() as pw:
        # No skip: missing browser/Playwright is a failing prerequisite for this security evidence.
        browser = pw.chromium.launch()
        context = browser.new_context()
        requested, errors, dialogs = [], [], []

        def gate(route):
            requested.append(route.request.url)
            parsed = urlsplit(route.request.url)
            path = Path(unquote(parsed.path)).resolve()
            allowed = parsed.scheme == "file" and (
                path == host.resolve() or (site.resolve() in path.parents and path.is_file())
            )
            route.continue_() if allowed else route.abort()
            assert allowed, f"request escaped the installed bundle: {route.request.url}"

        context.route("**/*", gate)
        for page_path in sorted(site.glob("*.html")):
            for embedded in (False, True):
                page = context.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))

                def dismiss_dialog(dialog):
                    dialogs.append(dialog.message)
                    dialog.dismiss()

                page.on("dialog", dismiss_dialog)
                if embedded:
                    host.write_text(
                        f'<iframe id="f" src="site/{page_path.name}" style="width:1200px;height:1200px"></iframe>'
                    )
                    page.goto(host.as_uri())
                    frame = page.frames[-1]
                else:
                    page.goto(page_path.as_uri())
                    frame = page.main_frame
                frame.wait_for_load_state("load")
                original = originals[page_path.name]
                assert frame.evaluate("document.documentElement.classList.contains('rvv-embedded')") == embedded
                _exercise(frame, original, embedded)
                # Navigation targets must resolve to installed files, not private artifacts.
                html_links = []
                for href in frame.locator("a[href]").evaluate_all("xs => xs.map(x => x.getAttribute('href'))"):
                    if href and not href.startswith(("#", "https:", "http:", "mailto:", "tel:")):
                        target = (site / href.split("#")[0]).resolve()
                        assert site.resolve() in target.parents and target.is_file(), href
                        if target.suffix == ".html":
                            html_links.append(href)
                assert html_links, f"navigation must be present on {original}"
                for href in set(html_links):
                    with frame.expect_navigation(wait_until="load"):
                        frame.locator("a[href]").evaluate_all(
                            "(xs, href) => xs.find(x => x.getAttribute('href') === href).click()", href
                        )
                    assert frame.url == (site / href).as_uri()
                    _assert_safe(frame)
                    frame.goto(page_path.as_uri())
                page.close()
        assert not errors and not dialogs
        assert requested and all(u.startswith("file://") for u in requested), requested
        browser.close()
