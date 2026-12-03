"""Real Chromium: hostile canonical data in the final localized bundle, standalone and iframe, offline."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.models import Game, SeasonPlan, Team, Tournament
from tournament_scheduler.pipeline.bundle_filenames import Locale, localized_names
from tournament_scheduler.pipeline.bundle_html import check_offline_links, localize

pytestmark = pytest.mark.integration
PAYLOAD = '<img src=x onerror="window.__pwned=1">'


def _hostile_bundle(tmp_path: Path) -> Path:
    home = Team(label=f"H{PAYLOAD}", club=f"Club{PAYLOAD}", age_group="U10")
    away = Team(label="</script><script>window.__pwned=1</script>", club="B", age_group="U10")
    tournaments = [
        Tournament(id="t-1", date=date(2027, 1, 15), arena=f"Arena{PAYLOAD}", age_group="U10",
                   host_club=f"Host{PAYLOAD}", teams=[home, away],
                   games=[Game(home=home, away=away, parallel_slot=1, round_number=1)]),
        # Season data that looks like a bundle filename must survive localization verbatim.
        Tournament(id="t-2", date=date(2027, 1, 22), arena="season_plan.html", age_group="U10",
                   host_club="season_plan_report.html", teams=[home, away],
                   games=[Game(home=home, away=away, parallel_slot=1, round_number=1)]),
    ]
    plan = SeasonPlan(start_date=date(2027, 1, 15), end_date=date(2027, 3, 15), tournaments=tournaments)
    root = tmp_path / "site"
    root.mkdir()
    HtmlExporter().export(plan, root / "season_plan.html")
    localize(root, localized_names(Locale.NB_NO))
    assert check_offline_links(root) == []
    return root


def _chromium(sync_api):
    pw = sync_api.sync_playwright().start()
    try:
        return pw, pw.chromium.launch()
    except Exception as exc:  # unavailable prerequisite is an explicit skip, reported as such
        pw.stop()
        pytest.skip(f"chromium unavailable: {exc}")


def _assert_safe(page, label):
    page.wait_for_load_state("load")
    for frame in page.frames:
        assert frame.evaluate("window.__pwned === undefined"), f"{label}: hostile data executed"
        assert frame.evaluate("document.querySelectorAll('img[src=\"x\"], img[onerror]').length === 0"), \
            f"{label}: hostile markup injected into the DOM"


def test_hostile_data_is_inert_standalone_and_in_iframe_offline(tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    site = _hostile_bundle(tmp_path)
    host = tmp_path / "host.html"
    host.write_text('<iframe id="f" src="site/sesongplan.html" style="width:900px;height:900px"></iframe>')
    pw, browser = _chromium(sync_api)
    try:
        context = browser.new_context()
        requested, errors, dialogs = [], [], []

        def gate(route):  # network blocked: only file:// may load
            requested.append(route.request.url)
            route.continue_() if route.request.url.startswith(("file://", "data:")) else route.abort()

        context.route("**/*", gate)
        for kind, url in (("standalone", (site / "sesongplan.html").as_uri()), ("iframe", host.as_uri())):
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            page.goto(url)
            page.wait_for_selector("#timeline .tournament-card", state="attached") if kind == "standalone" \
                else page.frame_locator("#f").locator("#timeline .tournament-card").first.wait_for(state="attached")
            _assert_safe(page, kind)
            inner = page.frames[-1]
            text = inner.evaluate("document.getElementById('timeline').innerText")
            assert "<img" in text, "hostile text must be displayed literally"
            assert inner.evaluate("TOURNAMENTS.some(t => t.a === 'season_plan.html' && t.h === 'season_plan_report.html')"), \
                "season data must not be rewritten by localization"
            assert (kind == "iframe") == inner.evaluate("document.documentElement.classList.contains('rvv-embedded')")
        assert not errors and not dialogs
        assert all(u.startswith(("file://", "data:", "about:")) for u in requested), requested
    finally:
        browser.close()
        pw.stop()
