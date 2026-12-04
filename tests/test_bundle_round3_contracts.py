"""Remaining round-three naming, options and shared-owner regressions."""

from __future__ import annotations

import csv
import json
import zipfile
from datetime import date

import pytest

from tests import test_bundle_companion_parity as companion_tests
from tournament_scheduler.models import Team, Game, Tournament, SeasonPlan
from tournament_scheduler.application.destinations.bundle_inventory import check_owned_zip
from tournament_scheduler.application.destinations.zip_destination import validate_member_names
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.bundle_html import check_offline_links
from tournament_scheduler.pipeline.export_parity.html_reader import _TOURNAMENTS_RE, _parse_payload
from tournament_scheduler.pipeline.export_parity.local_bundle import check_companions
from tournament_scheduler.pipeline.local_bundle import _privacy_summary
from tournament_scheduler.pipeline.pages_bundle import build_public_bundle
from tournament_scheduler.pipeline.privacy_report import POLICY_VERSION


rendered = companion_tests.rendered


@pytest.mark.parametrize(
    "names",
    [["Dir/a.csv", "dir/b.csv"], ["A/B/c.csv", "A/b/d.csv"], *[[f"{p}{n}.csv"] for p in ("COM", "LPT") for n in "¹²³"]],
)
def test_portable_component_names(names):
    with pytest.raises(ValueError):
        validate_member_names(names)


def test_original_zip_names_checked_before_zipfile_normalization(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a.csv", "a")
    data = archive.read_bytes().replace(b"a.csv", b"a\x00csv")
    archive.write_bytes(data)
    with pytest.raises(ValueError, match="unsupported|unsafe|normalized"):
        check_owned_zip(archive)


@pytest.mark.parametrize(
    "body",
    [
        '<svg><animate attributeName="href" to="https://evil.test/x"/></svg>',
        '<svg><rect filter="url(https://evil.test/x)"/></svg>',
        '<svg><rect mask="url(https://evil.test/x)"/></svg>',
        '<style>body{background:image-set("https://evil.test/x" type("image/png") 1x)}</style>',
        '<style>:root{--resource:"https://evil.test/x"}body{background:image-set(var(--resource) 1x)}</style>',
        '<img src="https://evil.test/x" SRC="local.png">',
    ],
)
def test_additional_unsupported_html_css_subset(tmp_path, body):
    (tmp_path / "index.html").write_text(body)
    assert check_offline_links(tmp_path)


@pytest.mark.parametrize("filename", ["season_plan.csv", "season_plan_overview.csv"])
@pytest.mark.parametrize("mutation", ["extra", "duplicate", "missing", "long-row"])
def test_exact_csv_schema(rendered, tmp_path, filename, mutation):
    import shutil

    shutil.copytree(rendered, tmp_path / "view")
    path = tmp_path / "view" / filename
    with path.open(newline="") as stream:
        rows = list(csv.reader(stream))
    if mutation == "extra":
        rows = [row + ["extra"] for row in rows]
    elif mutation == "duplicate":
        rows = [row + [row[0]] for row in rows]
    elif mutation == "missing":
        rows = [row[:-1] for row in rows]
    else:
        rows[1].append("extra")
    with path.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    assert any("CSV" in p for p in check_companions(tmp_path / "view"))


@pytest.mark.parametrize("mutation", ["game-round", "pause-round"])
def test_round_identity_uses_domain_ical_owner(tmp_path, mutation):
    from tournament_scheduler.html.html_exporter import HtmlExporter
    from tournament_scheduler.csv.csv_exporter import CsvExporter
    from tournament_scheduler.ical.ical_exporter import ICalExporter

    teams = [Team(label=f"{c}1", club=c, age_group="U10") for c in "ABC"]
    tournament = Tournament(
        id="odd",
        date=date(2027, 1, 15),
        arena="Arena",
        age_group="U10",
        teams=teams,
        games=[Game(teams[0], teams[1], 0, 1), Game(teams[0], teams[2], 0, 2), Game(teams[1], teams[2], 0, 3)],
        start_time="10:00",
        host_club="A",
    )
    plan = SeasonPlan(start_date=date(2026, 9, 1), end_date=date(2027, 4, 30), tournaments=[tournament])
    HtmlExporter().export(plan, tmp_path / "season_plan.html")
    CsvExporter().export(plan, tmp_path / "season_plan.csv")
    ICalExporter().export_tournament_summary(plan, tmp_path / "season_plan.ics")
    path = tmp_path / "season_plan.html"
    text = path.read_text()
    _, payload, error = _parse_payload(text)
    assert not error and payload
    if mutation == "game-round":
        payload[0]["m"][0][3] += 10
    else:
        key = next(iter(payload[0]["b"]))
        payload[0]["b"]["999"] = payload[0]["b"].pop(key)
    path.write_text(_TOURNAMENTS_RE.sub(lambda _: "const TOURNAMENTS = " + json.dumps(payload) + ";", text))
    assert check_companions(tmp_path)


@pytest.mark.parametrize("mode", ["--bundle-recover", "--bundle-dir", "--bundle-zip"])
@pytest.mark.parametrize("option", [["--work-dir", ".pipeline"], ["--export-dir", "export"], ["--flat"]])
def test_explicit_ignored_staging_options_refused_even_at_default_values(tmp_path, mode, option):
    args = ["season", "export", "--root", str(tmp_path / "canonical"), mode, str(tmp_path / "out"), *option]
    if mode != "--bundle-recover":
        args += ["--season", "2026-2027"]
    assert main(args) == 2
    assert not list(tmp_path.iterdir())


def test_recovery_options_and_canonical_boundary(tmp_path, capsys):
    for option in (
        ["--season", "2026-2027"],
        ["--presentation-only"],
        ["--bundle-locale", "en-US"],
        ["--allow-finding", "reviewed"],
        ["--bundle-dir", "other"],
        ["--bundle-zip", "other"],
    ):
        assert main(["season", "export", "--bundle-recover", str(tmp_path / "out"), *option]) == 2
    assert (
        main(
            [
                "season",
                "export",
                "--bundle-recover",
                str(tmp_path / "canonical" / "child"),
                "--root",
                str(tmp_path / "canonical"),
                "--json",
            ]
        )
        == 1
    )
    assert not list(tmp_path.iterdir())
    capsys.readouterr()
    assert (
        main(
            [
                "season",
                "export",
                "--bundle-recover",
                str(tmp_path / "share"),
                "--root",
                str(tmp_path / "canonical"),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["action"] == "none"


@pytest.mark.parametrize(
    "allowed,expected_status,count",
    [
        (frozenset(), "blocked", 0),
        (frozenset({"unused"}), "blocked", 0),
        (frozenset({"placeholder-not-a-real-secret", "unused"}), "ok", 1),
    ],
)
def test_privacy_summary_uses_sanitizer_evidence_not_supplied_patterns(tmp_path, allowed, expected_status, count):
    source = tmp_path / "source"
    source.mkdir()
    (source / "season_plan.html").write_text("<p>password=placeholder-not-a-real-secret</p>")
    result = build_public_bundle(str(source), str(tmp_path / "public"), allow_findings=allowed)
    assert result.status == expected_status
    summary = _privacy_summary(tmp_path / "pages_privacy_report.json", allowed, verdict=str(result.status))
    assert summary["policy"] == POLICY_VERSION
    assert summary["verdict"] == expected_status
    assert summary["acknowledged_findings"] == count
    assert summary["supplied_acknowledgement_patterns"] == len(allowed)
    assert "placeholder" not in json.dumps(summary)
