import os
from datetime import date

import pytest

from tests.repository_sync_support import git_identity, remote_pair  # noqa: F401 - shared fixtures
from tournament_scheduler.application.canonical_season import played_lock
from tournament_scheduler.season.baseline_overlay import SEASON_ROOT_ENV_VAR
from tournament_scheduler.testing.canonical_input import (
    build_canonical_planner,
    canonical_input_has_teams,
    load_canonical_input_data,
    load_canonical_roster,
    load_canonical_season_window,
)


def pytest_collection_modifyitems(config, items):
    """Keep ``live`` tests opt-in so they cannot run accidentally.

    A ``live`` test depends on a real upstream source (network) and is not
    part of the quick or full lane. Selecting ``-m live`` is not enough on its
    own: the source has to be explicitly requested with ``RVV_LIVE_TESTS=1``
    (what ``scripts/check live`` and the scheduled live CI job set) so a local
    ``pytest -m live`` cannot surprise the developer with network traffic.
    """
    if os.environ.get("RVV_LIVE_TESTS") == "1":
        return
    skip_live = pytest.mark.skip(reason="live external-source test; set RVV_LIVE_TESTS=1 to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def _isolate_ambient_canonical_season_root(monkeypatch):
    """Keep planning/verification tests independent of local canonical state.

    A developer machine may have a deliberately promoted ``season/``
    directory, and planning/verification otherwise resolve canonical state
    from that root by default -- which would make the suite's result depend
    on unrelated local operator state.  Tests that exercise canonical
    resolution pass an explicit ``root``/``canonical_season_root`` and are
    unaffected.
    """
    monkeypatch.setenv(SEASON_ROOT_ENV_VAR, "/nonexistent/rvv-canonical-season")


@pytest.fixture(autouse=True)
def _nothing_is_played_yet():
    """Keep fixture seasons in the future, whatever day the suite runs.

    Canonical writes lock tournaments dated before today. A test about played
    tournaments sets ``played_lock.current_day`` itself.
    """
    # Its own patch, so a test that undoes its patches does not undo this one.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(played_lock, "current_day", lambda: date(2000, 1, 1))
        yield


@pytest.fixture
def canonical_input_data(request):
    data = load_canonical_input_data()
    if request.node.get_closest_marker("slow") and not data.get("teams"):
        pytest.skip("canonical input.xlsx has no registered teams")
    return data


@pytest.fixture
def canonical_roster():
    if not canonical_input_has_teams():
        pytest.skip("canonical input.xlsx has no registered teams")
    return load_canonical_roster()


@pytest.fixture
def canonical_season_window():
    return load_canonical_season_window()


# Canonical planner fixtures exercise the real input.xlsx roster and may build
# the full Stage 3 plan. Tests that use them should opt into pytest.mark.slow;
# run explicitly with: python3 -m pytest -m slow --no-cov
@pytest.fixture
def canonical_planner():
    if not canonical_input_has_teams():
        pytest.skip("canonical input.xlsx has no registered teams")
    planner, start, end = build_canonical_planner()
    return planner, start, end


@pytest.fixture
def canonical_plan(canonical_planner):
    planner, start, end = canonical_planner
    plan = getattr(planner, "_canonical_plan", None)
    if plan is None:
        plan = planner.build_plan(start, end)
    return planner, plan, start, end
