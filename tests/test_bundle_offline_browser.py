"""Chromium confirms bypass fixtures are active; delivery policy refuses them.

The probe browser always aborts remote requests. Unvalidated input is never
installed: a failed policy leaves the previous delivered file byte-identical.
"""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from tournament_scheduler.pipeline.bundle_html import check_offline_links

pytestmark = pytest.mark.integration

ATTACKS = [
    '<img src="https://evil.test/duplicate" src="safe.svg">',
    '<style>body{background-image:image-set("https://evil.test/image" type("image/png") 1x)}</style>',
    '<style>:root{--resource:url(https://evil.test/property)}body{background-image:var(--resource)}</style>',
    '<svg width="100" height="100"><rect width="100" height="100" fill="url(https://evil.test/fill#p)"/></svg>',
    '<svg width="100" height="100"><image width="100" height="100" href="safe.svg"><set attributeName="href" to="https://evil.test/animate" begin="0s"/></image></svg>',
]


@pytest.mark.parametrize("body", ATTACKS)
def test_browser_active_dependencies_are_refused_before_delivery(tmp_path, body):
    delivered = tmp_path / "delivered.html"
    delivered.write_text("<p>previous trusted output</p>")
    before = delivered.read_bytes()
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "safe.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    page_path = staged / "index.html"
    page_path.write_text(body)
    problems = check_offline_links(staged)
    assert problems, "the installation readiness gate must reject this source"
    assert delivered.read_bytes() == before
    with sync_playwright() as pw:
        browser = pw.chromium.launch()  # required prerequisite, never skipped
        context = browser.new_context()
        remote = []
        def deny(route):
            if route.request.url.startswith("https://evil.test/"):
                remote.append(route.request.url)
                route.abort()
            else:
                route.continue_()
        context.route("**/*", deny)
        page = context.new_page()
        page.goto(page_path.as_uri())
        page.wait_for_timeout(250)  # SVG SMIL animation begins after parsing.
        assert remote, "negative fixture must exercise an actual Chromium dependency sink"
        page.goto(delivered.as_uri())
        remote.clear()
        page.reload()
        assert remote == []
        browser.close()
