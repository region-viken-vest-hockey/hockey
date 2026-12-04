"""Active/remote dependency refusals across HTML, SVG and external CSS."""
from __future__ import annotations

import pytest

from tournament_scheduler.pipeline.bundle_html import check_offline_links


@pytest.mark.parametrize("body", [
    '<iframe srcdoc="&lt;script src=https://evil.test/x.js&gt;&lt;/script&gt;"></iframe>',
    '<svg><image xlink:href="https://evil.test/x.svg"></image></svg>',
    '<a href="https://example.org" ping="https://evil.test/track">click</a>',
    '<img src="data:text/html;base64,PHNjcmlwdD4=">',
    '<script src="data:text/javascript,alert(1)"></script>',
    '<object data="data:image/svg+xml,%3Csvg/%3E"></object>',
    '<div style="background: u\\72l(https://evil.test/x)"></div>',
    '<style>@im\\70ort "https://evil.test/x.css";</style>',
    '<style>x {background: image-set("https://evil.test/x" 1x)}</style>',
    '<style>x {background: url(/root.png)}</style>',
    '<style>x {background: url(../outside.png)}</style>',
    '<style>x {background: url(missing.png)}</style>',
    '<img src="data:image/svg+xml,%3Csvg%3E%3Cscript%3Ealert(1)%3C/script%3E%3C/svg%3E">',
])
def test_active_or_remote_html_dependencies_refused(tmp_path, body):
    (tmp_path / "index.html").write_text(body)
    assert check_offline_links(tmp_path)


@pytest.mark.parametrize("css", [
    '@import "https://evil.test/x.css";',
    'x {background: u\\72l(https://evil.test/x)}',
    'x {background: url(/root.png)}',
    'x {background: url(../../outside.png)}',
    'x {background: url(missing.png)}',
    'x {background: image-set("https://evil.test/x" 1x)}',
])
def test_external_css_uses_same_containment_and_existence_checks(tmp_path, css):
    (tmp_path / "styles").mkdir()
    (tmp_path / "styles" / "site.css").write_text(css)
    (tmp_path / "index.html").write_text('<link rel="stylesheet" href="styles/site.css">')
    assert check_offline_links(tmp_path)


def test_contained_css_dependency_and_outbound_navigation_allowed(tmp_path):
    (tmp_path / "image.png").write_bytes(b"fixture")
    (tmp_path / "styles").mkdir()
    (tmp_path / "styles" / "site.css").write_text('x {background: url(../image.png)}')
    (tmp_path / "index.html").write_text('<link rel="stylesheet" href="styles/site.css"><a href="https://example.org">site</a>')
    assert check_offline_links(tmp_path) == []
