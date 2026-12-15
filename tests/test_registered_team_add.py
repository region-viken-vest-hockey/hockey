"""Late-registered team addition: owner-boundary and CLI-path regressions (hermetic)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_season_state import _candidate, _stage_plan
from tournament_scheduler.application.canonical_season.registered_team_pool import (
    RegisteredTeamPoolRefusal,
    registration_identities,
)
from tournament_scheduler.application.canonical_season import registered_team_proof as proof_mod
from tournament_scheduler.application.canonical_season.participation_fairness import participation_fairness_report
from tournament_scheduler.application.canonical_season.replacement_refusals import ReplacementRefusal
from tournament_scheduler.application.canonical_season.store_facade import (
    approve_tournament,
    canonical_state_revision,
    load_decisions,
    load_schedule,
    promote_from_stage3,
    replace_participant,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.pipeline.state import PipelineState

SEASON = "2026-2027"
CLUBS = ["Frisk Asker", "Holmen", "Jar", "Skien"]


def _real_club_candidate() -> dict:
    cand = _candidate()
    names = dict(zip("ABCD", CLUBS))
    t = cand["tournaments"][0]
    t["host_club"] = names["A"]
    t["teams"] = [
        {"club": names[x["club"]], "label": x["label"], "age_group": "U10"} for x in t["teams"]
    ]
    return cand


@pytest.fixture
def season(tmp_path: Path):
    state = PipelineState(tmp_path / ".pipeline")
    _stage_plan(state, _real_club_candidate())
    root = tmp_path / "season"
    promote_from_stage3(work_dir=tmp_path / ".pipeline", root=root, actor="t")
    approve_tournament(
        season=SEASON, tournament_id="u10-a-20260912", root=root, actor="b", note="ice", participants_locked=False
    )
    return root, tmp_path


def _csv(tmp_path: Path, extra: list[str]) -> str:
    rows = ["club,label,age_group"] + [f"{c},{l},U10" for c, l in zip(CLUBS, ["A1", "B1", "C1", "D1"])] + extra
    path = tmp_path / "registered.csv"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return str(path)


def _svc(root):
    return CanonicalSeasonService(root=root)


def _add(root, csv, **kw):
    args = dict(season=SEASON, club="Frisk Asker", label="A2", age_group="U10",
                effective_from="2026-12-06", request_id="late-1", registration_input=csv, actor="t")
    args.update(kw)
    if not args.get("dry_run") and "expected_registration_fingerprint" not in args:
        args["expected_registration_fingerprint"] = registration_identities(csv)[1]
    return _svc(root).add_registered_team(**args)


def prov_fp(sched):
    return sched["verification_context"]["registered_team_additions"][0]["registration_input_fingerprint"]


def _snapshot(root):
    return load_schedule(SEASON, root=root), load_decisions(SEASON, root=root)


def test_late_team_fails_before_and_is_replaceable_after(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    blocked = replace_participant(season=SEASON, tournament_id="u10-a-20260912", root=root,
                                  remove_team_label="B1", add_team_label="A2", dry_run=True, request_id="r")
    assert blocked["verdict"]["applicable"] is False
    assert "not a registered U10 participant" in blocked["verdict"]["blockers"][0]
    with pytest.raises(ReplacementRefusal) as exc:
        replace_participant(season=SEASON, tournament_id="u10-a-20260912", root=root,
                            remove_team_label="B1", add_team_label="A2", request_id="r")
    assert exc.value.code == "not_a_registered_same_age_team"

    preview = _add(root, csv, dry_run=True)
    sched_before, dec_before = _snapshot(root)
    assert preview["verdict"]["applicable"] is True
    assert preview["preservation_proof"] == {"unexpected_changes": [], "preserved": True}
    rev = preview["before_canonical_revision"]
    assert rev == canonical_state_revision(sched_before, dec_before)

    done = _add(root, csv, expected_revision=rev)
    assert done["status"] == "applied" and done["reload_verified"] is True
    sched, dec = _snapshot(root)
    assert {"club": "Frisk Asker", "label": "A2", "age_group": "U10"} in sched["verification_context"]["problem"]["teams"]
    assert len(sched["verification_context"]["problem"]["teams"]) == 5
    # Nothing but the pool/provenance/history changed.
    assert proof_mod.unexpected_changes(
        {"schedule": sched_before, "decisions": dec_before, "export_context": None},
        {"schedule": sched, "decisions": dec, "export_context": None},
        allow_revision=True,
    ) == []
    assert sched["plan"] == sched_before["plan"]
    assert dec["decisions"] == dec_before["decisions"]  # approvals/locks untouched
    assert prov_fp(sched) == registration_identities(csv)[1]
    prov = sched["verification_context"]["registered_team_additions"][0]
    assert prov["effective_from"] == "2026-12-06" and prov["request_id"] == "late-1"
    assert dec["history"][-1]["event"] == "registered_team_added"
    assert dec["history"][-1]["details"]["effective_from"] == "2026-12-06"

    # Original path: the new team is now a registered replacement candidate.
    ok = replace_participant(season=SEASON, tournament_id="u10-a-20260912", root=root,
                             remove_team_label="B1", add_team_label="A2", dry_run=True, request_id="r2")
    assert ok["verdict"]["applicable"] is True


def test_dry_run_writes_nothing(season) -> None:
    root, tmp = season
    before = {p.name: p.read_bytes() for p in (root / SEASON).iterdir() if p.is_file()}
    _add(root, _csv(tmp, ["Frisk Asker,A2,U10"]), dry_run=True)
    after = {p.name: p.read_bytes() for p in (root / SEASON).iterdir() if p.is_file()}
    assert before == after


def test_visible_to_participation_fairness(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    _add(root, csv, expected_revision=_add(root, csv, dry_run=True)["before_canonical_revision"])
    report = participation_fairness_report(_svc(root), season=SEASON)
    rows = [r for r in report["rows"] if r["club"] == "Frisk Asker"]
    assert rows[0]["registered_teams"] == 2


@pytest.mark.parametrize(
    "kw,code",
    [
        ({"club": "Nonexistent IK"}, "unknown_club"),
        ({"age_group": "U99"}, "unknown_age_group"),
        ({"label": "B1", "club": "Holmen", "age_group": "U10"}, "noop_or_dup"),
    ],
)
def test_typed_refusals_and_noop(season, kw, code) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10", "Nonexistent IK,A2,U10", "Frisk Asker,A2,U99"])
    if code == "noop_or_dup":
        res = _add(root, csv, dry_run=True, **kw)
        assert res["status"] == "noop"
        return
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv, dry_run=True, **kw)
    assert exc.value.code == code


def test_duplicate_label_refused(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Holmen,A1,U10"])  # label A1 already used by Frisk Asker in U10
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv, dry_run=True, club="Holmen", label="A1")
    assert exc.value.code == "duplicate_label"


def test_unregistered_in_input_refused(season) -> None:
    root, tmp = season
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, _csv(tmp, []), dry_run=True)
    assert exc.value.code == "not_in_registration_input"


def test_stale_and_missing_revision_rejected_and_reapply_is_noop(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv)
    assert exc.value.code == "expected_revision_required"
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv, expected_revision="deadbeef")
    assert exc.value.code == "stale_revision"
    assert len(_snapshot(root)[0]["verification_context"]["problem"]["teams"]) == 4

    rev = _add(root, csv, dry_run=True)["before_canonical_revision"]
    _add(root, csv, expected_revision=rev)
    again = _add(root, csv, dry_run=True)
    assert again["status"] == "noop"
    teams = _snapshot(root)[0]["verification_context"]["problem"]["teams"]
    assert len(teams) == 5
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:  # old reviewed revision is stale now
        _add(root, csv, expected_revision=rev)
    assert exc.value.code == "stale_revision"


def test_cli_dry_run_then_apply(season, capsys) -> None:
    from tournament_scheduler.cli.args import build_parser
    from tournament_scheduler.cli.season_command import _cmd_season

    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    base = ["season", "add-registered-team", "--season", SEASON, "--root", str(root), "--club", "Frisk Asker",
            "--team", "A2", "--age-group", "U10", "--effective-from", "2026-12-06", "--request-id", "cli-1",
            "--registration-input", csv, "--json"]
    parser = build_parser()
    assert _cmd_season(parser.parse_args(base + ["--dry-run"])) == 0
    reviewed = json.loads(capsys.readouterr().out)
    assert _cmd_season(parser.parse_args(base + [
        "--apply", "--expected-revision", reviewed["before_canonical_revision"],
        "--expected-registration-fingerprint", reviewed["registration_input_fingerprint"]])) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "applied"


def test_proof_rejects_stray_change_in_any_other_field(season, monkeypatch) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    sched, dec = _snapshot(root)
    snap = _svc(root).load(SEASON)
    after = json.loads(json.dumps(proof_mod.state_of(snap)))
    before = json.loads(json.dumps(after))
    after["schedule"]["verification_context"]["problem"]["teams"].append({"club": "x", "label": "y", "age_group": "U10"})
    assert proof_mod.unexpected_changes(before, after) == []  # allowed append
    after["schedule"]["some_other_top_level_field"] = 1
    assert proof_mod.unexpected_changes(before, after) == ["schedule.some_other_top_level_field"]
    after["schedule"].pop("some_other_top_level_field")
    after["schedule"]["verification_context"]["problem"]["teams"][0]["label"] = "mutated"
    assert proof_mod.unexpected_changes(before, after)

    # End to end: a candidate that also edits an unrelated field blocks apply and writes nothing.
    import tournament_scheduler.application.canonical_season.registered_team_add as add_mod
    real = add_mod.unexpected_changes
    def stray(b, a, **kw):
        a = json.loads(json.dumps(a))
        a["schedule"]["created_at"] = "tampered"
        return real(b, a, **kw)
    monkeypatch.setattr(add_mod, "unexpected_changes", stray)
    rev = _add(root, csv, dry_run=True)["before_canonical_revision"]
    blocked = _add(root, csv, dry_run=True)
    assert blocked["verdict"]["applicable"] is False
    assert "schedule.created_at" in blocked["preservation_proof"]["unexpected_changes"]
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv, expected_revision=rev)
    assert exc.value.code == "candidate_not_admissible"
    assert _snapshot(root) == (sched, dec)


def test_registration_input_fingerprint_bound_between_dry_run_and_apply(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    preview = _add(root, csv, dry_run=True)
    fp = preview["registration_input_fingerprint"]
    assert fp == registration_identities(csv)[1]
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _svc(root).add_registered_team(season=SEASON, club="Frisk Asker", label="A2", age_group="U10",
                                       effective_from="2026-12-06", request_id="x", registration_input=csv,
                                       expected_revision=preview["before_canonical_revision"])
    assert exc.value.code == "expected_registration_fingerprint_required"
    # The input gains an unrelated team after review: apply is refused, nothing written.
    before = _snapshot(root)
    changed = _csv(tmp, ["Frisk Asker,A2,U10", "Holmen,H9,U10"])
    assert changed == csv
    with pytest.raises(RegisteredTeamPoolRefusal) as exc:
        _add(root, csv, expected_revision=preview["before_canonical_revision"],
             expected_registration_fingerprint=fp)
    assert exc.value.code == "registration_input_changed"
    assert _snapshot(root) == before


def test_added_team_appears_in_inspect_candidates(season) -> None:
    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    svc = _svc(root)

    def labels():
        found = svc.replacement_candidates(season=SEASON, tournament_id="u10-a-20260912",
                                           replace_team_label="B1")
        text = json.dumps(found, default=str)
        return text

    assert "A2" not in labels()
    _add(root, csv, expected_revision=_add(root, csv, dry_run=True)["before_canonical_revision"])
    assert '"A2"' in labels()


def test_late_team_on_sealed_season_keeps_seal_baseline_and_decisions(season) -> None:
    from tournament_scheduler.publication.projection_guard import tournament_projection
    from tournament_scheduler.publication.baseline import is_published_sealed

    root, tmp = season
    svc = _svc(root)
    schedule, decisions = _snapshot(root)
    problem = schedule["verification_context"]["problem"]
    projection = tournament_projection(schedule["plan"], problem)
    svc.seal_published_season(
        season=SEASON, publication_id="2026-09-22T0908",
        canonical_revision=canonical_state_revision(schedule, decisions),
        published_at="2026-09-22T09:14:53+00:00", published_projection=projection,
        publication_canonical_projection=projection, materializations=[], actor="t",
    )
    sealed_sched, sealed_dec = _snapshot(root)
    assert is_published_sealed(sealed_dec)
    assert svc.season_lifecycle_report(SEASON)["sealed"] is True

    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    preview = _add(root, csv, dry_run=True)
    assert preview["verdict"]["applicable"] is True
    done = _add(root, csv, expected_revision=preview["before_canonical_revision"])
    assert done["status"] == "applied" and done["reload_verified"] is True

    after_sched, after_dec = _snapshot(root)
    assert is_published_sealed(after_dec)
    report = svc.season_lifecycle_report(SEASON)
    assert report["sealed"] is True
    assert report["published_baseline"]["canonical_revision"] == canonical_state_revision(schedule, decisions)
    assert svc.verify_sealed_reconciliation(SEASON)["ok"] is True
    assert after_sched["plan"] == sealed_sched["plan"]  # placements/bookings/participants
    assert json.dumps(after_dec["decisions"], sort_keys=True) == json.dumps(sealed_dec["decisions"], sort_keys=True)
    for key in ("season_lifecycle", "export_state", "tournament_booking_evidence", "manual_booking_assertions"):
        assert after_dec.get(key) == sealed_dec.get(key)
    assert {"club": "Frisk Asker", "label": "A2", "age_group": "U10"} in after_sched["verification_context"]["problem"]["teams"]


def test_proof_provenance_is_append_only(season) -> None:
    snap = _svc(season[0]).load(SEASON)
    before = json.loads(json.dumps(proof_mod.state_of(snap)))
    ctx = before["schedule"]["verification_context"]
    ctx["registered_team_additions"] = [{"request_id": "old"}]
    after = json.loads(json.dumps(before))
    after["schedule"]["verification_context"]["registered_team_additions"].append({"request_id": "new"})
    assert proof_mod.unexpected_changes(before, after) == []
    del after["schedule"]["verification_context"]["registered_team_additions"]
    assert proof_mod.unexpected_changes(before, after) == ["schedule.verification_context.registered_team_additions"]
    after["schedule"]["verification_context"]["registered_team_additions"] = [{"request_id": "rewritten"}]
    assert proof_mod.unexpected_changes(before, after)
    # First addition may create the list.
    del before["schedule"]["verification_context"]["registered_team_additions"]
    after["schedule"]["verification_context"]["registered_team_additions"] = [{"request_id": "new"}]
    assert proof_mod.unexpected_changes(before, after) == []


def test_cli_apply_fails_when_reload_not_verified(season, capsys, monkeypatch) -> None:
    from tournament_scheduler.application import canonical_season_service as svc_mod
    from tournament_scheduler.cli.args import build_parser
    from tournament_scheduler.cli.season_command import _cmd_season

    root, tmp = season
    csv = _csv(tmp, ["Frisk Asker,A2,U10"])
    base = ["season", "add-registered-team", "--season", SEASON, "--root", str(root), "--club", "Frisk Asker",
            "--team", "A2", "--age-group", "U10", "--effective-from", "2026-12-06", "--request-id", "cli-2",
            "--registration-input", csv]
    parser = build_parser()
    assert _cmd_season(parser.parse_args(base + ["--dry-run", "--json"])) == 0
    reviewed = json.loads(capsys.readouterr().out)
    real = svc_mod.CanonicalSeasonService.add_registered_team

    def unverified(self, **kw):
        return {**real(self, **kw), "reload_verified": False}

    monkeypatch.setattr(svc_mod.CanonicalSeasonService, "add_registered_team", unverified)
    apply = base + ["--apply", "--expected-revision", reviewed["before_canonical_revision"],
                    "--expected-registration-fingerprint", reviewed["registration_input_fingerprint"]]
    assert _cmd_season(parser.parse_args(apply)) == 1
    captured = capsys.readouterr()
    assert "reload_verified=false" in captured.err
    assert "\u2713" not in captured.out
