"""A publish shows what changes from the live site and waits for confirmation of exactly that."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_publish_rerun_after_incomplete import Workspace, _git
from tests.test_publish_rerun_after_incomplete import workspace as workspace  # noqa: PLC0414 - pytest fixture
from tests.test_published_season_sealing import _effective_projection
from tests.test_republish_binding import SECOND, _export, _make_current
from tests.test_republish_binding import published as published  # noqa: PLC0414 - pytest fixture
from tournament_scheduler.cli.pipeline_orchestrator import publish_confirmation
from tournament_scheduler.cli.publish_changes_text import render_changes
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.publish_changes import CHANGES_KEY
from tournament_scheduler.pipeline.run_manifest import RunManifest


def _page(tournaments: list[dict], *, style: str = "") -> str:
    data = json.dumps(tournaments, ensure_ascii=False)
    return f"<style>{style}</style><h1>plan</h1><script>\nconst TOURNAMENTS = {data};\nshow();\n</script>"


def _next_export(space: Workspace, *, page: str | None = None, **facts) -> tuple[Path, str]:
    """A second export where the first tournament has other *facts*; returns it with that tournament's id."""

    directory = _export(space, SECOND, style="old")
    if page is not None:
        (directory / "season_plan.html").write_text(page, encoding="utf-8")
    path = directory / "export_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    tournament_id = next(iter(manifest["schedule_projection"]))
    manifest["schedule_projection"][tournament_id].update(facts)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    _make_current(space, directory, "audit-2")
    return directory, tournament_id


def _changes(result) -> dict:
    return result.details[CHANGES_KEY]


def _cli(space: Workspace, *flags: str) -> int:
    return main([
        "operator", "publish", "--work-dir", str(space.work_dir), "--repo-dir", str(space.repo),
        "--export-dir", str(space.export_dir), "--no-verify", *flags,
    ])


def test_changed_tournament_is_shown_with_published_and_new_value(published) -> None:
    before = next(iter(_effective_projection(published.season_root).values()))
    _directory, tournament_id = _next_export(published, start_time="18:00")

    changes = _changes(published.publish(dry_run=True))

    assert changes["published_run_id"] == "run-2026-09-28T09-08"
    assert changes["tournaments"]["summary"]["changed"] == 1
    (row,) = changes["tournaments"]["rows"]
    assert (row["id"], row["change"]) == (tournament_id, "start_time")
    assert (row["before"], row["after"]) == (before["start_time"], "18:00")
    table = render_changes(changes)
    assert tournament_id in table and "18:00" in table and changes["code"] in table


def test_nothing_is_published_until_the_shown_changes_are_confirmed(published, capsys) -> None:
    _next_export(published, page=_page([{"id": "a", "ts": "12:00"}]))
    live = published.public_commits()

    assert _cli(published, "--confirm-public") == 1
    assert published.public_commits() == live
    shown = capsys.readouterr().out
    assert "season_plan.html" in shown
    code = _changes(published.publish(confirm_changes=""))["code"]
    assert code in shown

    assert _cli(published, "--confirm-public", "--confirm", "0000000000") == 1
    assert published.public_commits() == live

    result = published.publish(confirm_changes=code)
    assert _changes(result)["code"] == code
    assert len(published.public_commits()) == len(live) + 1


def test_a_code_does_not_cover_a_later_change(published) -> None:
    directory, _tournament_id = _next_export(published)
    (directory / "season_plan.html").write_text(_page([{"id": "a", "ts": "12:00"}]), encoding="utf-8")
    code = _changes(published.publish(dry_run=True))["code"]
    (directory / "season_plan.html").write_text(_page([{"id": "a", "ts": "13:00"}]), encoding="utf-8")
    live = published.public_commits()

    result = published.publish(confirm_changes=code)

    assert result.status == "blocked"
    assert "gjelder ikke lenger" in result.summary
    assert _changes(result)["code"] != code
    assert published.public_commits() == live


def test_a_code_does_not_cover_a_season_published_in_between(published) -> None:
    first = published.export_dir
    _next_export(published, page=_page([{"id": "a", "ts": "12:00"}]))
    second = published.export_dir
    code = _changes(published.publish(dry_run=True))["code"]

    clone = published.repo.parent / "other"
    _git(published.repo.parent, "clone", "-q", "-b", "gh-pages", str(published.remote), str(clone))
    (clone / "latest" / "season_plan.html").write_text(_page([{"id": "a", "ts": "11:00"}]), encoding="utf-8")
    (clone / "latest" / "_season_meta.json").write_text(
        json.dumps({"run_id": "run-other", "bundle_fingerprint": "other"}), encoding="utf-8"
    )
    _git(clone, "commit", "-qam", "Publish season run run-other")
    _git(clone, "push", "-q", "origin", "gh-pages")

    assert first != second
    result = published.publish(confirm_changes=code)
    assert result.status == "blocked"
    changes = _changes(result)
    assert changes["published_run_id"] == "run-other"
    # The export behind that run is unknown here, so equality is never claimed.
    assert changes["tournaments"]["status"] == "not_determinable"
    assert changes["page_only"][0] == {
        "id": "a", "date": None, "age_group": None, "host_club": None,
        "change": "start_time", "before": "11:00", "after": "12:00",
    }
    assert "KAN IKKE BEKREFTES" in render_changes(changes)


def _live_page(space: Workspace, tournaments: list[dict]) -> None:
    """Replace the season page of the live site, leaving its season identity alone."""

    clone = space.repo.parent / "live-page"
    _git(space.repo.parent, "clone", "-q", "-b", "gh-pages", str(space.remote), str(clone))
    (clone / "latest" / "season_plan.html").write_text(_page(tournaments), encoding="utf-8")
    _git(clone, "commit", "-qam", "live page")
    _git(clone, "push", "-q", "origin", "gh-pages")


def test_booking_and_approval_shown_to_visitors_are_reported(published) -> None:
    _live_page(published, [{"id": "a", "obs": "booked", "bs": "x"}, {"id": "b", "ap": "approved"}, {"id": "c", "tr": "1"}])
    _next_export(published, page=_page([
        {"id": "a", "obs": "action_required", "bs": "y"}, {"id": "b", "ap": "pending_review"}, {"id": "c", "tr": "2"},
    ]))

    changes = _changes(published.publish(dry_run=True))

    assert [(row["id"], row["change"]) for row in changes["states"]] == [
        ("a", "booking"), ("b", "approval"), ("c", "details"),
    ]
    table = render_changes(changes)
    assert "3 turneringer endret" in table
    assert "Bare andre detaljer er endret for 1: c" in table
    assert "ikke bekreftet (krever oppfølging)" in table and "ikke godkjent ennå" in table


def test_a_tournament_new_on_the_page_shows_its_booking_and_approval(published) -> None:
    """Also one that is back after a cancellation, since cancelled tournaments are not on this page."""

    _live_page(published, [{"id": "a"}])
    _next_export(published, page=_page([
        {"id": "a"}, {"id": "b", "obs": "not_booked", "bs": "x", "bac": "unmatched", "ap": "pending_review"},
    ]))

    changes = _changes(published.publish(dry_run=True))

    assert [(row["id"], row["change"]) for row in changes["page_only"]] == [("b", "added")]
    assert [(row["id"], row["change"], row["before"], row["after"]) for row in changes["states"]] == [
        ("b", "booking", None, "not_booked"),
        ("b", "calendar", None, "unmatched"),
        ("b", "approval", None, "pending_review"),
    ]
    booking = next(line for line in render_changes(changes).splitlines() if "ikke bekreftet (ikke booket)" in line)
    assert booking.split("Booking")[1].split() == ["–", "ikke", "bekreftet", "(ikke", "booket)"]


def test_page_facts_that_the_season_data_does_not_explain_are_shown(published) -> None:
    team = {"c": "Jar", "l": "Jar Blå", "g": "U10"}
    _live_page(published, [{"id": "a", "ts": "12:00", "p": [team]}, {"id": "gone"}])
    _next_export(published, page=_page([{"id": "a", "ts": "17:00", "p": [{**team, "l": "Jar Rød"}]}]))

    changes = _changes(published.publish(dry_run=True))

    assert changes["tournaments"]["status"] == "unchanged"
    assert [(row["id"], row["change"]) for row in changes["page_only"]] == [
        ("gone", "removed"), ("a", "start_time"), ("a", "participants"),
    ]
    table = render_changes(changes)
    assert "IKKE forklarer" in table and "17:00" in table
    assert "-Jar Blå" in table and "+Jar Rød" in table


def test_page_facts_that_the_season_data_explains_are_not_repeated(published) -> None:
    old = next(iter(_effective_projection(published.season_root).items()))
    _live_page(published, [{"id": old[0], "ts": old[1]["start_time"]}])
    _next_export(published, page=_page([{"id": old[0], "ts": "18:00"}]), start_time="18:00")

    changes = _changes(published.publish(dry_run=True))

    assert [row["change"] for row in changes["tournaments"]["rows"]] == ["start_time"]
    assert changes["page_only"] == []


def test_guest_places_and_long_texts_say_what_changed() -> None:
    known = {"id": "a", "date": None, "age_group": None, "host_club": None}
    text = "Same explanation that is repeated in both of the two versions, "
    rows = [
        {**known, "change": "guest_slots", "before": [], "after": [{"id": "g", "status": "open"}]},
        {**known, "change": "cancellation_reason", "before": text + "old end", "after": text + "new end"},
    ]
    table = render_changes({
        "first_publication": False, "published_run_id": "r", "export": "e", "code": "c", "pages": [], "states": [],
        "page_only": [], "tournaments": {"status": "changed", "summary": None, "rows": rows},
    })
    assert "ingen" in table and "ledig" in table
    assert "old end" in table and "new end" in table


def test_booking_state_and_removed_file_are_shown(published) -> None:
    clone = published.repo.parent / "other"
    _git(published.repo.parent, "clone", "-q", "-b", "gh-pages", str(published.remote), str(clone))
    (clone / "latest" / "season_plan.html").write_text(_page([{"id": "a", "bac": "associated"}]), encoding="utf-8")
    (clone / "latest" / "season_changes.html").write_text("old", encoding="utf-8")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "live")
    _git(clone, "push", "-q", "origin", "gh-pages")
    _next_export(published, page=_page([{"id": "a", "bac": "unmatched"}]))

    changes = _changes(published.publish(dry_run=True))

    assert changes["tournaments"]["status"] == "unchanged"
    (state,) = changes["states"]
    assert (state["change"], state["before"], state["after"]) == ("calendar", "associated", "unmatched")
    assert {"path": "season_changes.html", "change": "removed"} in changes["pages"]
    table = render_changes(changes)
    assert "ikke funnet i kalenderen" in table and "fjernes" in table


def test_styling_alone_is_reported_as_appearance(published) -> None:
    directory, _tournament_id = _next_export(published)
    (directory / "season_plan.html").write_text("<style>new</style><h1>plan</h1>", encoding="utf-8")

    pages = {entry["path"]: entry["change"] for entry in _changes(published.publish(dry_run=True))["pages"]}

    assert pages["season_plan.html"] == "appearance"


def test_unreadable_live_site_publishes_nothing(published) -> None:
    _next_export(published, page=_page([{"id": "a"}]))
    code = _changes(published.publish(dry_run=True))["code"]
    _git(published.repo, "remote", "set-url", "origin", str(published.repo.parent / "gone.git"))

    result = published.publish(confirm_changes=code)

    assert result.status == "blocked"
    assert "kunne ikke vises" in result.summary

    # Neither a question nor an earlier answer may lead to a publication while the changes are unknown.
    questions = RunManifest(published.work_dir).all_questions()
    for overrides in ({"confirm_public": False}, {"dry_run": True}, {}):
        stopped = published.publish(**overrides)
        assert stopped.status == "blocked"
        assert "kunne ikke vises" in stopped.summary
    assert RunManifest(published.work_dir).all_questions() == questions


def test_first_publication_must_be_confirmed_too(workspace) -> None:
    result = workspace.publish(confirm_changes="")

    assert result.status == "blocked"
    assert _changes(result)["first_publication"] is True
    assert "Ingenting er publisert fra før" in render_changes(_changes(result))
    assert workspace.publish(confirm_changes=_changes(result)["code"]).status == "ok"


def test_an_interrupted_publication_is_completed_without_a_new_code(workspace, monkeypatch) -> None:
    code = _changes(workspace.publish(confirm_changes=""))["code"]
    with monkeypatch.context() as failing:
        failing.setattr(
            "tournament_scheduler.publication.export_lifecycle.promote_export_manifest",
            lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full")),
        )
        assert workspace.publish(confirm_changes=code).status == "failed"

    assert workspace.publish(confirm_changes=code).status == "ok"
    assert len(workspace.public_commits()) == 1


def test_a_durable_answer_covers_only_the_changes_it_was_asked_about(published) -> None:
    directory, _tournament_id = _next_export(published, page=_page([{"id": "a", "ts": "12:00"}]))
    asked = published.publish(confirm_public=False)
    question = next(line.split("=", 1)[1] for line in asked.evidence if line.startswith("question_id="))
    RunManifest(published.work_dir).answer_question(question, "godkjenn")

    (directory / "season_plan.html").write_text(_page([{"id": "a", "ts": "13:00"}]), encoding="utf-8")
    assert published.publish(confirm_public=False).status == "blocked"
    (directory / "season_plan.html").write_text(_page([{"id": "a", "ts": "12:00"}]), encoding="utf-8")
    assert published.publish(confirm_public=False).status == "ok"


@pytest.mark.parametrize(("answer", "published_now"), [("publiser", True), ("ja", False), ("", False)])
def test_a_person_at_the_terminal_is_asked(published, monkeypatch, capsys, answer, published_now) -> None:
    _next_export(published, page=_page([{"id": "a", "ts": "12:00"}]))
    live = published.public_commits()
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(publish_confirmation, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))
    questions: list[str] = []
    monkeypatch.setattr("builtins.input", lambda prompt: questions.append(prompt) or answer)

    _cli(published, "--confirm-public")

    assert len(questions) == 1
    assert "season_plan.html" in capsys.readouterr().out
    assert (len(published.public_commits()) > len(live)) is published_now


def test_json_and_dry_run_never_ask(published, monkeypatch, capsys) -> None:
    _next_export(published, page=_page([{"id": "a", "ts": "12:00"}]))
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(publish_confirmation, "sys", SimpleNamespace(stdin=terminal, stdout=terminal))
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("must not ask"))
    live = published.public_commits()

    assert _cli(published, "--confirm-public", "--json") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["details"][CHANGES_KEY]["code"]
    assert _cli(published, "--dry-run") == 0
    assert published.public_commits() == live


