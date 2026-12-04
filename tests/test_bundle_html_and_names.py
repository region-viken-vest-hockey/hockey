"""Reference-aware localization, structural offline checks and the one filename catalog."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tournament_scheduler.pipeline.bundle_filenames import (
    CATALOG, Locale, bundle_readme, filename_table, localized_names,
)
from tournament_scheduler.pipeline.bundle_html import check_offline_links, localize

DOC = Path("docs/offline-html-bundle.md")


def page(root: Path, name: str, body: str):
    (root / name).write_text(f"<!doctype html><html><body>{body}</body></html>", encoding="utf-8")


def test_localize_rewrites_references_not_season_data(tmp_path):
    page(tmp_path, "season_plan.html",
         '<a href="season_plan_report.html#x">r</a><a href=season_plan.ics>i</a>'
         '<script>const T=[{"a":"season_plan.html","l":"href=\\"season_plan.ics\\""}];</script>'
         '<p>Se season_plan.html</p><a data-excluded-href="season_plan.csv" href="#">x</a>')
    page(tmp_path, "season_plan_report.html", "")
    (tmp_path / "season_plan.ics").write_text("x")
    names = localized_names(Locale.NB_NO)
    localize(tmp_path, names)
    html = (tmp_path / "sesongplan.html").read_text()
    assert 'href="rapport.html#x"' in html and 'href="sesongplan.ics"' in html
    assert '"a":"season_plan.html"' in html and "Se season_plan.html" in html
    assert 'data-excluded-href="season_plan.csv"' in html
    assert not (tmp_path / "season_plan.html").exists()


@pytest.mark.parametrize("body,expected", [
    ('<img srcset="https://x.test/a.png 1x">', "prohibited"),
    ('<base href="https://x.test/">', "base"),
    ('<script src=https://x.test/a.js></script>', "prohibited"),
    ('<link rel=stylesheet href="//x.test/a.css">', "prohibited"),
    ('<a href="/root.html">x</a>', "prohibited"),
    ('<a href="gone.html">x</a>', "dangling"),
    ('<style>@import "https://x.test/a.css";</style>', "prohibited"),
    ('<div style="background:url(https://x.test/a.png)"></div>', "prohibited"),
    ('<meta http-equiv="refresh" content="0;url=a">', "refresh"),
])
def test_structural_offline_check_flags_remote_dependencies(tmp_path, body, expected):
    page(tmp_path, "a.html", body)
    assert any(expected in p for p in check_offline_links(tmp_path))


def test_outbound_navigation_is_allowed_but_excluded_href_is_not_a_link(tmp_path):
    page(tmp_path, "a.html",
         '<a href="https://example.org/x">out</a><a href="mailto:a@b.c">m</a>'
         '<a data-excluded-href="missing.html" href="#">d</a><a href="b.html?q=1#f">b</a>')
    page(tmp_path, "b.html", "")
    assert check_offline_links(tmp_path) == []


def test_all_locales_and_readme_derive_from_catalog(tmp_path):
    for locale in Locale:
        names = localized_names(locale)
        assert set(names) == set(CATALOG) and len(set(names.values())) == len(names)
        readme = bundle_readme(locale, names)
        assert all(f"]({n})" in readme for n in names.values())
        assert "WordPress" in readme and "season_plan" not in readme.replace(names["season_plan.html"], "") or locale == Locale.EN_US
    nb, nn = localized_names(Locale.NB_NO), localized_names(Locale.NN_NO)
    assert nb["season_plan.html"] == "sesongplan.html"
    assert nb["manual_schedule.html"] == nn["manual_schedule.html"] == "manuell_oppfolging.html"
    assert "Opne" in bundle_readme(Locale.NN_NO, nn) and "Open " in bundle_readme(Locale.EN_US, localized_names(Locale.EN_US))
    joined = " ".join(n for loc in Locale for n in localized_names(loc).values())
    assert not re.search(r"sesjon|oppgjin", joined)


def test_docs_table_is_generated_from_the_catalog():
    assert filename_table() in DOC.read_text(encoding="utf-8")
