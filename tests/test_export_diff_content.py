"""Content that the export comparer must see inside HTML pages and workbooks."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from tournament_scheduler.publication.export_diff.artifacts import normalize_artifact
from tournament_scheduler.publication.export_diff.compare import compare_artifact
from tournament_scheduler.publication.export_diff.render import _difference_lines


def _html(path: Path, body: str) -> Path:
    path.write_text(f"<html><meta name='season-revision' content='{path.name}'>{body}</html>", encoding="utf-8")
    return path


def _sheet(path: Path, rows: list[list[str]]) -> Path:
    workbook = Workbook()
    sheet = workbook.worksheets[0]
    sheet.title = "Plan"
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def _compare(old: Path, new: Path, name: str, **options) -> dict:
    return compare_artifact(old, new, name, tournament_data_clean=False, **options)


def test_changed_time_in_page_data_is_a_content_change(tmp_path: Path) -> None:
    page = "<script>const TOURNAMENTS = [{{\"id\": \"t1\", \"ts\": \"{}\"}}];\nrender();</script><p>plan</p>"
    old = _html(tmp_path / "a", page.format("13:00")).rename(tmp_path / "a.html")
    new = _html(tmp_path / "b", page.format("12:00")).rename(tmp_path / "b.html")

    entry = _compare(old, new, "season_plan.html")

    assert entry["status"] == "changed"
    assert entry["classification"] == "tournament_data"
    assert entry["appearance_differs"] is False
    assert entry["summary"]["data"]["samples"] == [
        {"at": "TOURNAMENTS[t1].ts", "before": '"13:00"', "after": '"12:00"'}
    ]
    assert "    TOURNAMENTS[t1].ts: '\"13:00\"' -> '\"12:00\"'" in _difference_lines(entry["summary"])


def test_page_data_is_matched_by_tournament_not_by_position(tmp_path: Path) -> None:
    one, two = '{"id": "t1", "d": "x"}', '{"id": "t2", "d": "y"}'
    old = _html(tmp_path / "a.html", f"<script>const TOURNAMENTS = [{one}, {two}];</script>")
    new = _html(tmp_path / "b.html", f"<script>const TOURNAMENTS = [{two}, {one}];</script>")

    assert _compare(old, new, "season_plan.html")["status"] == "identical"


def test_script_code_and_styling_are_flagged_but_are_not_content(tmp_path: Path) -> None:
    old = _html(tmp_path / "a.html", "<style>a{}</style><script>let rows = []; run(1);</script><p>x</p>")
    code = _html(tmp_path / "b.html", "<style>a{}</style><script>let rows = []; run(2);</script><p>x</p>")
    style = _html(tmp_path / "c.html", "<style>b{}</style><script>let rows = []; run(1);</script><p>x</p>")

    for changed in (code, style):
        entry = _compare(old, changed, "season_plan.html")
        assert (entry["status"], entry["appearance_differs"]) == ("identical", True)
    assert _compare(old, old, "season_plan.html")["appearance_differs"] is False


def test_javascript_literals_are_code_and_repeated_names_stay_apart(tmp_path: Path) -> None:
    page = _html(tmp_path / "a.html", "<script>const A = ['x']; const B = [1]; { const B = [2]; }</script>")

    assert normalize_artifact(page).cells == {"B[0]": "1", "B#2[0]": "2"}


def test_inserted_workbook_row_is_one_added_tournament(tmp_path: Path) -> None:
    heading = ["Dato", "Starttid", "Turnerings-ID"]
    old = _sheet(tmp_path / "a.xlsx", [heading, ["1", "10:00", "t1"], ["3", "12:00", "t3"]])
    new = _sheet(tmp_path / "b.xlsx", [heading, ["1", "10:00", "t1"], ["2", "11:00", "t2"], ["3", "12:30", "t3"]])

    summary = _compare(old, new, "season_plan.xlsx", sample_limit=None)["summary"]

    assert (summary["changed"], summary["added"], summary["removed"]) == (1, 3, 0)
    assert {"at": "Plan![t3] Starttid", "before": "12:00", "after": "12:30"} in summary["samples"]


def test_rows_for_several_teams_in_one_tournament_are_kept_apart(tmp_path: Path) -> None:
    heading = ["Lag-ID", "Lag", "RVV-ID"]
    old = _sheet(tmp_path / "a.xlsx", [heading, ["A", "A1", "t1"], ["B", "B1", "t1"], ["", "?", "t1"], ["", "!", "t1"]])
    new = _sheet(tmp_path / "b.xlsx", [heading, ["B", "B2", "t1"], ["A", "A1", "t1"], ["", "?", "t1"], ["", "!", "t1"]])

    summary = _compare(old, new, "season_plan_spond.xlsx")["summary"]

    assert summary["samples"] == [{"at": "Plan![t1 / B] Lag", "before": "B1", "after": "B2"}]
