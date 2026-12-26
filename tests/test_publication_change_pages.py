"""The public change page of one publication: content, public safety, ordering and links."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_pages_publish import _init_repo_with_remote, _write_export_bundle
from tests.test_published_season_sealing import (
    _current_revision,
    _effective_projection,
    _publication_export,
    _tournaments_abc,
    _write_canonical,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.pipeline.activity_publication import public_text_findings
from tournament_scheduler.pipeline.club_messages import expire_section
from tournament_scheduler.pipeline.pages_publish import publish, rollback_to_run
from tournament_scheduler.pipeline.publication_change_pages import change_page_slug
from tournament_scheduler.pipeline.publication_changes_view import render_html
from tournament_scheduler.pipeline.publication_lifecycle import pending_change_record, record_publication_seal
from tournament_scheduler.publication.decision_snapshot import decision_snapshot
from tournament_scheduler.publication.evidence import build_republish_delta
from tournament_scheduler.publication.export_lifecycle import promote_export_manifest
from tournament_scheduler.publication.projection_guard import (
    FULL_OPERATIONAL_PROJECTION_SCHEMA,
    FULL_OPERATIONAL_PROJECTION_VERSION,
)
from tournament_scheduler.publication.public_changes import public_publication_changes

SEASON = "2026-2027"
FIXTURE = Path(__file__).parent / "fixtures" / "publication_changes" / "2026-12-20T2214.json"


def _entry(tid: str = "t1", **fields) -> dict:
    return {
        "projection_schema": FULL_OPERATIONAL_PROJECTION_SCHEMA,
        "projection_schema_version": FULL_OPERATIONAL_PROJECTION_VERSION,
        "id": tid,
        "age_group": "U10",
        "date": "2027-01-16",
        "start_time": "10:00",
        "end_time": "12:00",
        "duration_minutes": 120,
        "arena": "Askerhallen",
        "host_club": "Frisk Asker",
        "cancelled": False,
        "cancellation_reason": "",
        "participants": ["Jar\x1fJar Rød\x1fU10", "Skien\x1fSkien\x1fU10"],
        "guest_slots": [],
        **fields,
    }


def _changes(before: list[dict], after: list[dict], *, decision_changes: dict | None = None, **kwargs) -> dict:
    old, new = ({entry["id"]: entry for entry in side} for side in (before, after))
    changes = public_publication_changes(
        {
            "previous_publication": {"published_at": "2026-12-01T10:00:00+00:00"},
            "republish_delta": build_republish_delta(old, new),
            "decision_changes": decision_changes,
        },
        before=old,
        after=new,
        **kwargs,
    )
    assert changes is not None
    return changes


def _page(*args, **kwargs) -> str:
    page = render_html(_changes(*args, **kwargs), published_at="2026-12-20T22:32:10+00:00")
    return page.split("</head>", 1)[1]


def test_december_correction_shows_the_exact_interval_duration_and_source():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    published = {entry["id"]: entry for entry in fixture["published"]}

    changes = public_publication_changes(fixture["record"], before={}, after=published)
    page = render_html(changes, published_at="2026-12-20T22:32:10+00:00")

    assert "JU8 · Frisk Asker" in page
    assert "Askerhallen · lørdag 13. mars 2027 · " in page and "rvv-0179" in page
    assert "13:00–14:20 &rarr;" in page and ">12:00–13:50</strong>" in page
    assert "80 &rarr; <strong>110</strong> min" in page
    assert "Booking i ishallens kalender" in page
    assert "Publisert 20. desember 2026 kl. 23:32" in page
    assert "Sammenlignet med publiseringen 1. november 2026 kl. 10:53" in page
    assert public_text_findings(page) == []


def test_added_and_removed_tournaments_show_identity_and_interval():
    page = _page([_entry("gone", host_club="Jutul")], [_entry("new", arena="Skien ishall")])

    assert "Lagt til (1)" in page and "Fjernet (1)" in page
    assert "U10 · Jutul" in page and "Skien ishall" in page
    assert "10:00–12:00 (120 min)" in page


def test_date_arena_host_and_age_group_changes_show_both_sides():
    page = _page([_entry()], [_entry(date="2027-01-17", arena="Skien ishall", host_club="Skien", age_group="U11")])

    assert "lørdag 16. januar 2027 &rarr; <strong>søndag 17. januar 2027</strong>" in page
    assert "Askerhallen &rarr; <strong>Skien ishall</strong>" in page
    assert "Frisk Asker &rarr; <strong>Skien</strong>" in page
    assert "U10 &rarr; <strong>U11</strong>" in page


def test_cancelled_and_restored_tournaments_have_their_own_sections():
    cancelled = {"cancelled": True, "cancellation_reason": "team_retirement"}
    page = _page([_entry("a"), _entry("b", **cancelled)], [_entry("a", **cancelled), _entry("b")])

    assert "Avlyst (1)" in page and "Gjenopptatt etter avlysning (1)" in page
    assert "Lag er trukket fra sesongen" in page


def test_participant_and_guest_slot_changes_are_listed():
    before = _entry(guest_slots=[{"id": "g1", "status": "open", "external_team": None}])
    after = _entry(
        participants=["Jar\x1fWildcats Rosa\x1fU10", "Skien\x1fSkien\x1fU10"],
        guest_slots=[{"id": "g1", "status": "filled", "external_team": {"club": "Private Club", "label": "X"}}],
    )

    page = _page([before], [after])

    assert "<dt>Nye lag</dt><dd>Wildcats Rosa (Jar)</dd>" in page
    assert "<dt>Lag ut</dt><dd>Jar Rød</dd>" in page
    assert "1 ledig &rarr; <strong>1 fylt</strong>" in page
    assert "Private Club" not in page


def test_unchanged_publication_says_so():
    assert "Ingen turneringer er endret" in _page([_entry()], [_entry()])


def test_public_facts_are_escaped():
    page = _page([_entry()], [_entry(arena='<script>alert("x")</script>', participants=["<b>\x1f<b>Lag\x1fU10"])])

    assert "<script>alert" not in page and "<b>Lag" not in page
    assert "&lt;script&gt;alert" in page


def test_free_text_and_internal_identifiers_never_reach_the_page():
    secrets = ["Ring Kari om dette", "operator-kari", "club-feedback:skien:private", "change:secret", "fp-secret", "note-secret"]
    page = _page(
        [_entry()],
        [_entry(cancelled=True, cancellation_reason=secrets[0], start_time="11:00", operator_note="note-secret")],
        decision_changes={
            "change_protections": {"added": ["change:secret"], "removed": []},
            "booking_changes": [
                {"tournament_id": "t1", "before": [], "after": [
                    {"status": "confirmed_booked", "reason": "Ring Kari om dette", "event_fingerprint": "fp-secret"}]}
            ],
        },
        protections=[
            {"id": "change:secret", "tournament_id": "t1", "request_id": secrets[2], "created_by": secrets[1], "note": secrets[5]}
        ],
    )

    assert "Tilbakemelding fra klubb" in page
    for secret in secrets:
        assert secret not in page


def test_operator_requests_are_not_presented_as_club_feedback():
    page = _page(
        [_entry()], [_entry(start_time="11:00")],
        decision_changes={"change_protections": {"added": ["c1"]}},
        protections=[{"id": "c1", "tournament_id": "t1", "request_id": "operator:repair"}],
    )

    assert "Årsak/kilde" not in page


def test_only_the_actual_playing_time_finding_is_retained_and_shown():
    def snapshot(code: str, status: str = "active") -> dict:
        return decision_snapshot(
            {"manual_booking_assertions": [
                {"tournament_id": "t1", "status": status, "booking_feasibility_warnings": [code]}]}
        )

    assert "playing_time_findings" not in snapshot("ice_time_governing_minimum")
    assert "playing_time_findings" not in snapshot("ice_time_playing_minimum", "superseded")
    findings = snapshot("ice_time_playing_minimum")["playing_time_findings"]
    page = _page([_entry()], [_entry(end_time="11:00", duration_minutes=60)], playing_time_findings=findings)

    assert "Bekreftet istid er kortere enn den planlagte spilletiden trenger." in page


@pytest.mark.parametrize(
    "delta",
    [None, {}, {"delta": None}, {"delta": {"added_tournament_ids": "x"}},
     {"delta": {"added_tournament_ids": [], "removed_tournament_ids": [], "field_changes": [], "schema_errors": ["x"]}}],
)
def test_a_record_without_a_trustworthy_delta_has_no_public_changes(delta):
    record = {"previous_publication": {"publication_id": "p1"}, "republish_delta": delta}

    assert public_publication_changes(record, before={}, after={}) is None


# --- Publishing: ordering, links and degradation ---------------------------


def _show(repo: Path, path: str) -> str | None:
    proc = subprocess.run(["git", "show", f"gh-pages:{path}"], cwd=repo, capture_output=True, text=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def _publish_season(repo: Path, publication_id: str, *, seal: bool = True) -> str:
    """Publish the current canonical state, seal it, and return its change page path."""

    root = repo / "season"
    export_dir = _publication_export(repo, root, publication_id, _effective_projection(root))
    pending = pending_change_record(export_dir, repo_dir=repo)
    bundle = repo / "bundle"
    _write_export_bundle(bundle, content=f"<h1>{publication_id}</h1>")
    result = publish(
        export_dir=str(bundle), run_id=f"run-{publication_id}", repo_dir=str(repo), push=False, pending_changes=pending,
        bundle_fingerprint=f"bundle-{publication_id}",
    )
    assert result.status == "ok", result.summary
    evidence = dict(item.split("=", 1) for item in result.evidence)
    if seal:
        promote_export_manifest(
            export_dir, expected_export_fingerprint="fp", source_run_id="run", pages_run_id=f"run-{publication_id}",
            pages_bundle_fingerprint="bundle", pages_commit=evidence["commit_sha"], pages_branch="gh-pages",
        )
        record_publication_seal(export_dir, repo_dir=repo)
    return f"history/changes/{change_page_slug(evidence['published_at'])}/index.html"


@pytest.fixture
def season_repo(tmp_path: Path) -> Path:
    repo = _init_repo_with_remote(tmp_path)
    _write_canonical(repo / "season", _tournaments_abc())
    return repo


def _move(repo: Path, tournament_id: str, start: str) -> None:
    CanonicalSeasonService(root=repo / "season").move_tournament(
        season=SEASON, tournament_id=tournament_id, start_time=start, actor="hemmelig-operator", note="hemmelig notat"
    )


def test_newest_publication_shows_its_own_changes_and_matches_the_retained_evidence_later(season_repo: Path):
    first = _publish_season(season_repo, "2026-09-21T0908")
    _move(season_repo, "rvv-1", "11:00")
    revision = _current_revision(season_repo / "season")
    second = _publish_season(season_repo, "2026-09-28T0908")

    assert "Første publisering" in _show(season_repo, first)
    pushed = _show(season_repo, second)
    assert "10:00–12:00 &rarr;" in pushed and ">11:00–13:00</strong>" in pushed
    assert "hemmelig" not in pushed and revision not in pushed
    history = _show(season_repo, "history/index.html")
    for path in (first, second):
        assert f'href="{path.removeprefix("history/").removesuffix("index.html")}"' in history

    _move(season_repo, "rvv-2", "12:00")
    third = _publish_season(season_repo, "2026-10-05T0908")
    # Only the messages to clubs expire. The facts are the same as when they were pushed.
    assert "gammel publisering" not in pushed
    assert _show(season_repo, second) == expire_section(pushed) != pushed
    newest = _show(season_repo, third)
    assert ">12:00–14:00</strong>" in newest and "gammel publisering" not in newest


def test_activity_publish_and_rollback_keep_change_pages_and_link_only_existing_ones(season_repo: Path):
    first = _publish_season(season_repo, "2026-09-21T0908")
    page = _show(season_repo, first)
    assert "gammel publisering" not in page
    bundle = season_repo / "activities-bundle"
    _write_export_bundle(bundle, content="<h1>activities</h1>")
    assert publish(
        export_dir=str(bundle), run_id="activities-1", repo_dir=str(season_repo), push=False,
        publication_scope="activities",
    ).status == "ok"
    # An activity publish does not touch the season, so the messages still hold.
    assert _show(season_repo, first) == page
    assert rollback_to_run(run_id="run-2026-09-21T0908", repo_dir=str(season_repo), push=False).status == "ok"

    history = _show(season_repo, "history/index.html")
    assert _show(season_repo, first) == expire_section(page) != page
    assert history.count("Vis endringer") == 1
    assert "Gjelder ikke sesongplanen" in history and "Ingen detaljer lagret" in history


@pytest.mark.parametrize("damage", ["missing", "corrupt", "tampered"])
def test_missing_or_damaged_evidence_is_listed_without_details_or_dead_link(season_repo: Path, damage: str):
    root = season_repo / "season"
    export_dir = _publication_export(season_repo, root, "2026-09-21T0908", _effective_projection(root))
    bundle = season_repo / "bundle"
    _write_export_bundle(bundle)
    # Published before change pages existed: no pending record, only retained evidence.
    result = publish(export_dir=str(bundle), run_id="run-1", repo_dir=str(season_repo), push=False)
    commit = next(item.split("=", 1)[1] for item in result.evidence if item.startswith("commit_sha="))
    promote_export_manifest(
        export_dir, expected_export_fingerprint="fp", source_run_id="run", pages_run_id="run-1",
        pages_bundle_fingerprint="bundle", pages_commit=commit, pages_branch="gh-pages",
    )
    record_publication_seal(export_dir, repo_dir=season_repo)
    evidence = root / SEASON / "evidence" / "publications" / "2026-09-21T0908"
    record_path = evidence / "publication_evidence.json"
    if damage == "missing":
        shutil.rmtree(evidence)
    elif damage == "corrupt":
        record_path.write_text("{not json", encoding="utf-8")
    else:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["decision_changes"] = {"available": True}
        record_path.write_text(json.dumps(record), encoding="utf-8")

    _write_export_bundle(bundle, content="<h1>next</h1>")
    assert publish(export_dir=str(bundle), run_id="run-2", repo_dir=str(season_repo), push=False).status == "ok"

    history = _show(season_repo, "history/index.html")
    assert "Vis endringer" not in history and "changes/" not in history
    assert history.count("Ingen detaljer lagret") == 2


def test_an_older_publication_gets_its_page_from_retained_evidence(season_repo: Path):
    path = _publish_season(season_repo, "2026-09-21T0908")
    subprocess.run(["git", "worktree", "add", str(season_repo / "wt"), "gh-pages"], cwd=season_repo, check=True, capture_output=True)
    worktree = season_repo / "wt"
    for command in (["rm", "-rq", "history/changes"], ["commit", "-qm", "Drop change pages"]):
        subprocess.run(["git", *command], cwd=worktree, check=True, capture_output=True)
    subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=season_repo, check=True)
    assert _show(season_repo, path) is None

    _move(season_repo, "rvv-1", "11:00")
    _publish_season(season_repo, "2026-09-28T0908")

    assert "Første publisering" in _show(season_repo, path)


def test_an_already_sealed_export_is_not_a_new_change(season_repo: Path):
    _publish_season(season_repo, "2026-09-21T0908")

    assert pending_change_record(season_repo / "export" / "2026-09-21T0908", repo_dir=season_repo) is None


def test_the_publish_action_hands_the_pending_changes_to_the_pages_publisher(tmp_path: Path, monkeypatch):
    from tournament_scheduler.pipeline import operator_action, publication_lifecycle

    repo = _init_repo_with_remote(tmp_path)
    bundle = tmp_path / "export"
    _write_export_bundle(bundle)
    pending = {
        "previous_publication": None, "republish_delta": None, "decision_changes": None,
        "before": {}, "after": {}, "protections": [], "playing_time_findings": [],
    }
    monkeypatch.setattr(operator_action, "_apply_publish_audit_gate", lambda **_: None)
    monkeypatch.setattr(publication_lifecycle, "pending_change_record", lambda *_args, **_kwargs: pending)

    result = operator_action._execute_publish_pages(
        work_dir=str(tmp_path / ".pipeline"), run_id="run-1", export_dir=str(bundle), repo_dir=str(repo),
        push=False, confirm_public=True, verify=False,
    )

    assert result.status in ("ok", "warning"), result.summary
    assert "Vis endringer" in _show(repo, "history/index.html")
