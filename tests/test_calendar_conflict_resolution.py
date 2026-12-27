"""Resolving fixed external calendar conflicts on a sealed season.

The runbook ``.agents/commands/rvv-miniputt/season/calendar-conflicts.md`` names
one command sequence per case. These tests run those sequences through the
public CLI: once on a small sealed season, and once on a copy of a real one.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
from datetime import date
from pathlib import Path

import pytest

from tests.calendar_coverage import known_calendars
from tests.test_published_season_sealing import (
    _current_revision,
    _problem,
    _tournament,
    _write_canonical,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.cli.args import build_parser
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.placement.calendar_conflicts import RUNBOOK
from tournament_scheduler.publication.projection_guard import tournament_projection

SEASON = "2026-2027"
REPO = Path(__file__).resolve().parents[1]
OWN, CLASH, OTHER = "rvv-1", "rvv-2", "rvv-3"


def _event(day: str, start: str, end: str, title: str) -> dict:
    return {
        "date": day,
        "start": start,
        "end": end,
        "availability": "fixed_busy",
        "calendar_event": title,
    }


@pytest.fixture
def sealed(tmp_path: Path) -> Path:
    """A sealed season: one own booking, one genuine clash, one clean tournament."""
    root = tmp_path / "season"
    tournaments = [
        _tournament(OWN, "2026-10-11", "10:00", "Alpha Arena", "Alpha"),
        _tournament(CLASH, "2026-10-18", "10:00", "Alpha Arena", "Alpha"),
        _tournament(OTHER, "2026-10-25", "10:00", "Alpha Arena", "Alpha"),
    ]
    for item in tournaments:
        labels = [team["label"] for team in item["teams"]]
        item["games"] = [{"home": labels[0], "away": labels[1], "parallel_slot": 0, "round_number": 1}]
    problem = _problem({"tournaments": tournaments})
    problem["start_date"], problem["end_date"] = "2026-09-01", "2027-04-30"
    problem["clubs"] = {"Alpha": "Alpha Arena"}
    problem.update(known_calendars(["Alpha"]))
    problem["club_busy_intervals"] = {
        "Alpha": [
            _event("2026-10-11", "10:00", "11:20", "Serierunde U10"),
            _event("2026-10-11", "11:30", "12:30", "U16 [trening]"),
            _event("2026-10-18", "11:00", "13:00", "U18 kamp"),
        ]
    }
    _write_canonical(root, tournaments, problem=problem)
    service = CanonicalSeasonService(root=root)
    projection = tournament_projection(service.load(SEASON).schedule["plan"], problem)
    service.seal_published_season(
        season=SEASON,
        publication_id="2026-09-21T0908",
        canonical_revision=_current_revision(root),
        published_at="2026-09-21T09:14:53+00:00",
        published_projection=projection,
        publication_canonical_projection=projection,
        materializations=[],
        actor="tester",
    )
    return root


def _season(root: Path, command: str, *args: str) -> int:
    return main(["season", command, "--season", SEASON, "--root", str(root), *args])


def _export(root: Path, target: Path) -> int:
    return _season(
        root, "export", "--flat", "--export-dir", str(target), "--work-dir", str(target.parent / ".pipeline")
    )


def _conflicts(root: Path, capsys) -> dict[str, dict]:
    capsys.readouterr()
    assert _season(root, "normalize-placements", "--dry-run", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    return {item["tournament_id"]: item for item in report["conflicts"]}


def _tournaments(root: Path) -> dict[str, dict]:
    plan = CanonicalSeasonService(root=root).load(SEASON).schedule["plan"]
    return {str(item["id"]): item for item in plan["tournaments"]}


def _reconciled(root: Path, capsys) -> bool:
    capsys.readouterr()
    assert _season(root, "lifecycle", "--json") == 0
    state = json.loads(capsys.readouterr().out)
    return bool(state["sealed"] and state["reconciliation"]["ok"])


def test_documented_commands_clear_each_conflict_and_export_succeeds(sealed, tmp_path, capsys) -> None:
    before = _tournaments(sealed)
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    target = tmp_path / "canonical-export"

    # The refusal names the tournaments, the events and the commands.
    assert _export(sealed, target) == 1
    refusal = " ".join(capsys.readouterr().out.split())
    assert f"{OWN}: U10, Alpha, Alpha Arena, 2026-10-11 10:00-12:00" in refusal
    assert "'Serierunde U10' 10:00-11:20" in refusal
    assert "'U16 [trening]' 11:30-12:30" in refusal  # external text is not rich markup
    assert f"{CLASH}: U10, Alpha, Alpha Arena, 2026-10-18 10:00-12:00" in refusal
    assert "'U18 kamp' 11:00-13:00" in refusal
    assert OTHER not in refusal
    for command in ("confirm-calendar-booking", "booking-set", "season move", "season batch", RUNBOOK):
        assert command in refusal
    assert "published_sealed" in refusal
    assert not target.exists()
    assert hashlib.sha256(json.dumps(_tournaments(sealed), sort_keys=True).encode()).hexdigest() == digest

    # Case 1: the event is the tournament's own booking. The exact shorter
    # interval also ends the apparent overlap with the next event.
    conflicts = _conflicts(sealed, capsys)
    assert set(conflicts) == {OWN, CLASH}
    own_event = next(e for e in conflicts[OWN]["conflicting_events"] if e["title"] == "Serierunde U10")
    confirm = ("--event-fingerprint", own_event["event_fingerprint"], "--tournament-id", OWN, "--note", "Club booking")
    assert _season(sealed, "confirm-calendar-booking", *confirm, "--dry-run") == 0
    assert _season(sealed, "confirm-calendar-booking", *confirm) == 0
    assert set(_conflicts(sealed, capsys)) == {CLASH}

    # One conflict is still unresolved, so the export still refuses.
    assert _export(sealed, target) == 1
    refusal = capsys.readouterr().out
    assert CLASH in refusal and OWN not in refusal

    # Case 3: a genuine clash moves to a verified slot.
    move = ("--tournament-id", CLASH, "--start-time", "13:00", "--request-id", "club-mail-1")
    assert _season(sealed, "move", *move, "--dry-run") == 0
    assert _tournaments(sealed)[CLASH] == before[CLASH]
    assert _season(sealed, "move", *move) == 0
    assert _conflicts(sealed, capsys) == {}

    assert _reconciled(sealed, capsys)
    assert _export(sealed, target) == 0
    assert (target / "season_plan.html").exists()
    after = _tournaments(sealed)
    assert after[OWN] == before[OWN]  # start and roster stand; the duration is a decision
    assert after[CLASH]["start_time"] == "13:00"
    assert after[OTHER] == before[OTHER]


def test_club_stated_interval_clears_a_conflict_only_when_it_fits(sealed, capsys) -> None:
    """Case 2: a stated interval is recorded exactly; the claim itself clears nothing."""
    booked = ("--tournament-id", CLASH, "--status", "booked", "--reference", "club mail 2026-10-01")
    assert _season(sealed, "booking-set", *booked) == 0
    assert CLASH in _conflicts(sealed, capsys)

    stated = ("--stated-start", "10:00", "--stated-end", "11:00", "--supersede", "--note", "club stated 10-11")
    assert _season(sealed, "booking-set", *booked, *stated) == 0
    assert CLASH not in _conflicts(sealed, capsys)
    assert _reconciled(sealed, capsys)


def test_genuine_clash_without_a_slot_is_cancelled_through_a_reviewed_batch(sealed, tmp_path, capsys) -> None:
    """Case 4."""
    operations = tmp_path / "cancel.json"
    operations.write_text(
        json.dumps(
            {
                "schema": "canonical-scenario/1",
                "scope": [CLASH],
                "operations": [{"op": "cancel", "tournament_id": CLASH, "reason": "No slot available"}],
            }
        ),
        encoding="utf-8",
    )
    before = _tournaments(sealed)
    preview_args = ("--operation", "batch", "--operations-file", str(operations), "--request-id", "cancel-1", "--json")
    capsys.readouterr()
    _season(sealed, "preview", *preview_args)
    preview = json.loads(capsys.readouterr().out)
    consequence_token = preview["verdict"]["review"]["token"]
    accept = ("--accept-reviewed-consequences", consequence_token, "--accept-regression-reason", "No slot available")
    _season(sealed, "preview", *preview_args, *accept)
    preview = json.loads(capsys.readouterr().out)
    assert preview["verdict"]["applicable"] is True, preview["verdict"]
    assert (
        _season(
            sealed, "batch", "--operations", str(operations), "--request-id", "cancel-1",
            "--expected-revision", preview["expected_revision"], "--reviewed-token", preview["reviewed_token"], *accept,
        )
        == 0
    ), capsys.readouterr().out
    after = _tournaments(sealed)
    assert after[CLASH]["cancelled"] is True
    assert after[CLASH]["cancellation_reason"] == "No slot available"
    assert {k: v for k, v in after.items() if k != CLASH} == {k: v for k, v in before.items() if k != CLASH}
    assert set(_conflicts(sealed, capsys)) == {OWN}
    assert _reconciled(sealed, capsys)


def test_export_reads_approvals_from_the_exported_root(sealed, monkeypatch) -> None:
    """A copied season must not inherit approvals from the checkout's own season."""
    import tournament_scheduler.pipeline.stage4_export as stage4

    seen: dict = {}

    def capture(*_args, **kwargs):
        seen.update(kwargs["effective_config_override"])
        raise RuntimeError("captured")

    monkeypatch.setattr(stage4, "run", capture)
    with pytest.raises(RuntimeError, match="captured"):
        _export(sealed, sealed.parent / "out")
    assert seen["canonical_season"] == SEASON
    assert seen["canonical_season_root"] == str(sealed)


def test_runbook_commands_parse_with_the_real_parser() -> None:
    text = (REPO / RUNBOOK).read_text(encoding="utf-8")
    blocks = [part.split("```", 1)[0] for part in text.split("```bash\n")[1:]]
    commands = [
        line
        for block in blocks
        for line in block.replace("\\\n", " ").splitlines()
        if line.startswith("scripts/rvv-miniputt ")
    ]
    assert len(commands) >= 10
    parser = build_parser()
    for command in commands:
        parser.parse_args(shlex.split(command)[1:])
    assert "--allow-" not in text


@pytest.mark.slow
def test_copied_real_season_drops_exactly_the_resolved_conflict(tmp_path, capsys) -> None:
    """Resolve one real own-booking conflict on a copy; nothing else changes.

    The copy has no publication history, so the export runs the conflict gate.
    The other conflicts need club evidence, so the export may still refuse, but
    then only for them.
    """
    source = REPO / "season" / SEASON
    if not (source / "schedule.json").exists():
        pytest.skip("no published season in this checkout")
    root = tmp_path / "season"
    shutil.copytree(source, root / SEASON)
    conflicts = _conflicts(root, capsys)
    today = date.today().isoformat()
    candidates = sorted(
        (
            item["date"] < today,
            item["date"],
            item["tournament_id"],
        )
        for item in conflicts.values()
        if len(item["conflicting_events"]) == 1
        and (item["conflicting_events"][0]["start"], item["conflicting_events"][0]["end"])
        == (item["start"], item["end"])
    )
    if not candidates:
        pytest.skip("the season has no own-booking conflict left to resolve")
    tournament_id = candidates[0][2]
    fingerprint = conflicts[tournament_id]["conflicting_events"][0]["event_fingerprint"]
    before = _tournaments(root)

    assert (
        _season(
            root, "confirm-calendar-booking", "--event-fingerprint", fingerprint,
            "--tournament-id", tournament_id, "--note", "Same booking as the club list",
        )
        == 0
    )

    assert _tournaments(root) == before
    remaining = _conflicts(root, capsys)
    assert set(remaining) == set(conflicts) - {tournament_id}
    assert _reconciled(root, capsys)
    rc = _export(root, tmp_path / "canonical-export")
    output = capsys.readouterr().out
    if remaining:
        assert rc == 1
        assert f"{len(remaining)} tournament(s) conflict with" in " ".join(output.split())
        assert f"- {tournament_id}:" not in output
    else:
        assert rc == 0
