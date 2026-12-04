"""Mutation tests at the delivered companion verifier boundary."""

from __future__ import annotations

import csv
import shutil
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar

from tests.test_local_bundle_cli import _fresh_season
from tournament_scheduler.pipeline.export_parity.local_bundle import check_companions


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    root = tmp_path_factory.mktemp("companions")
    with pytest.MonkeyPatch.context() as mp:
        from tournament_scheduler.season.baseline_overlay import SEASON_ROOT_ENV_VAR

        mp.setenv(SEASON_ROOT_ENV_VAR, "/nonexistent/rvv-canonical-season")
        _fresh_season(root, mp)
    assert check_companions(root / "ordinary") == []
    return root / "ordinary"


@pytest.mark.parametrize(
    "filename,field",
    [
        *(("season_plan.csv", f) for f in ("date", "arena", "age_group", "home", "away", "parallel_slot")),
        *(
            ("season_plan_overview.csv", f)
            for f in (
                "date",
                "arena",
                "age_group",
                "host_club",
                "team_count",
                "game_count",
                "furthest_travel",
                "cancelled",
                "cancellation_reason",
            )
        ),
    ],
)
def test_every_compared_csv_field_is_enforced(rendered, tmp_path, filename, field):
    shutil.copytree(rendered, tmp_path / "view")
    path = tmp_path / "view" / filename
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    assert fields is not None
    rows[0][field] = "corrupt"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    assert check_companions(tmp_path / "view")


@pytest.mark.parametrize(
    "mutation",
    [
        "uid",
        "duplicate",
        "missing",
        "extra",
        "summary",
        "location",
        "description",
        "status",
        "start",
        "end",
        "all-day",
        "rrule",
        "rdate",
        "exdate",
        "recurrence-id",
        "non-utc",
        "categories",
    ],
)
def test_ics_semantics_are_enforced(rendered, tmp_path, mutation):
    shutil.copytree(rendered, tmp_path / "view")
    path = tmp_path / "view" / "season_plan.ics"
    cal = Calendar.from_ical(path.read_bytes())
    event = cal.walk("VEVENT")[0]
    if mutation in {"uid", "summary", "location", "description", "status"}:
        event[mutation] = "corrupt"
    elif mutation in {"duplicate", "extra"}:
        import copy

        other = copy.deepcopy(event)
        if mutation == "extra":
            other["uid"] = "other"
        cal.add_component(other)
    elif mutation == "missing":
        cal.subcomponents.remove(event)
    elif mutation in {"rrule", "rdate", "exdate", "recurrence-id", "categories"}:
        event.add(
            mutation,
            {"freq": "DAILY"}
            if mutation == "rrule"
            else "other"
            if mutation == "categories"
            else event.decoded("dtstart"),
        )
    elif mutation == "non-utc":
        value = event.decoded("dtstart").astimezone(ZoneInfo("Europe/Oslo"))
        del event["dtstart"]
        event.add("dtstart", value)
    else:
        key = "dtend" if mutation == "end" else "dtstart"
        value = event.decoded(key)
        del event[key]
        event.add(key, value.date() if mutation == "all-day" else value + timedelta(minutes=1))
    path.write_bytes(cal.to_ical())
    assert check_companions(tmp_path / "view")


def test_unexpected_pause_is_not_ignored(rendered, tmp_path):
    shutil.copytree(rendered, tmp_path / "view")
    path = tmp_path / "view" / "season_plan.csv"
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    assert fields is not None
    rows.append({**rows[0], "home": "(Pause)", "parallel_slot": ""})
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    assert check_companions(tmp_path / "view")
