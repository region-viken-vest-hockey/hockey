"""The same plan always gives the same page, whatever order Python hands out set members in."""

from __future__ import annotations

from types import SimpleNamespace

from tournament_scheduler.html.data_computation import compute_club_stats


def test_club_stats_are_in_name_order() -> None:
    clubs = ["Tønsberg", "Jar", "Skien", "Holmen", "Kongsberg", "Jutul"]
    plan = SimpleNamespace(tournaments=[SimpleNamespace(host_club=club, teams=[], cancelled=False) for club in clubs])
    stats, names = compute_club_stats(plan, {})
    assert list(stats) == names == sorted(clubs)
