"""Hermetic legal season fixtures shared by the canonical property modules."""

from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.testing.reviewed_export import write_reviewed_stage4_export
from tournament_scheduler.application.canonical_season.store_facade import promote_from_stage3


def _teams(club_letters=("A", "B", "C", "D")):
    return [
        {"club": club, "label": f"{club}1", "age_group": "U10"}
        for club in club_letters
    ]


def _tournament(t_id, *, date_str="2026-09-12", arena="Arena A", host="A", teams=None):
    teams = teams if teams is not None else _teams((host, "B", "C", "D"))
    labels = [team["label"] for team in teams]
    games = [
        {"home": labels[i], "away": labels[j], "parallel_slot": 0, "round_number": 1}
        for i in range(len(labels))
        for j in range(i + 1, len(labels))
    ]
    return {
        "id": t_id,
        "date": date_str,
        "arena": arena,
        "age_group": "U10",
        "host_club": host,
        "teams": teams,
        "games": games,
        "start_time": "10:00",
    }


def _promote(tmp_path, tournaments):
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    plan = {"start_date": "2026-09-01", "end_date": "2027-04-30", "tournaments": tournaments}
    state.write_stage(StageName.PLANNING, {"plan": plan}, status=StageStatus.DONE)
    write_reviewed_stage4_export(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    return root


def _host_a_problem(events):
    return {
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "teams": _teams(),
        "age_groups": ["U10"],
        "ice_time_minutes": {"U10": 120},
        "rounds_per_tournament": {"U10": 3},
        "parallel_games": {"U10": 2},
        "club_calendar_status": {"A": "known"},
        "club_busy_intervals": {"A": events},
    }


def _valid_tournaments_for_promotion():
    """Same host with unique team labels to avoid participation conflicts."""
    return [
        _tournament("t1", date_str="2026-09-12", arena="Arena A", host="A",
                    teams=[{"club": "A", "label": "A1", "age_group": "U10"},
                           {"club": "B", "label": "B1", "age_group": "U10"},
                           {"club": "C", "label": "C1", "age_group": "U10"},
                           {"club": "D", "label": "D1", "age_group": "U10"}]),
        _tournament("t2", date_str="2026-09-19", arena="Arena B", host="A",
                    teams=[{"club": "A", "label": "A2", "age_group": "U10"},
                           {"club": "E", "label": "E1", "age_group": "U10"},
                           {"club": "F", "label": "F1", "age_group": "U10"},
                           {"club": "G", "label": "G1", "age_group": "U10"}]),
        _tournament("t3", date_str="2026-09-26", arena="Arena C", host="A",
                    teams=[{"club": "A", "label": "A3", "age_group": "U10"},
                           {"club": "H", "label": "H1", "age_group": "U10"},
                           {"club": "I", "label": "I1", "age_group": "U10"},
                           {"club": "J", "label": "J1", "age_group": "U10"}]),
    ]
