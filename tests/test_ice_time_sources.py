"""Ice-time source port: manual, file and live adapters (#968)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from tournament_scheduler.application.ice_time_sources.authority import Authority
from tournament_scheduler.application.ice_time_sources.diff import ChangeKind, diff_snapshots
from tournament_scheduler.application.ice_time_sources.validation import IceTimeValidationError
from tournament_scheduler.application.ice_time_sources.verdict import (
    HealthStatus, Verdict, availability_verdict, find_conflicts, source_health,
)
from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from tournament_scheduler.application.ports.ice_time import (
    Completeness, ConflictKind, IceTimeSourcePort, SourceScope, WindowKind,
)
from tournament_scheduler.infrastructure.ice_time.file_import import file_source, import_snapshot
from tournament_scheduler.infrastructure.ice_time.live import LiveCalendarSource, LivePayload
from tournament_scheduler.infrastructure.ice_time.manual import (
    ManualSnapshotStore, build_manual_snapshot, manual_source,
)

OSLO = ZoneInfo("Europe/Oslo")
NOW = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
START = datetime(2026, 11, 7, 9, tzinfo=OSLO)
END = datetime(2026, 11, 7, 12, tzinfo=OSLO)
SCOPE = SourceScope("rink-a", datetime(2026, 11, 1, tzinfo=OSLO), datetime(2026, 12, 1, tzinfo=OSLO))
AVAIL = WindowKind.AVAILABLE


AUTH = Authority("ola", "rink-a November", NOW - timedelta(days=1), NOW + timedelta(days=30),
                 "rink-a", SCOPE.from_date, SCOPE.to_date)
COVER = ("rink-a", SCOPE.from_date, SCOPE.to_date)


def manual(windows=((START, END, AVAIL),), complete=True, scope=SCOPE, authority=None):
    return build_manual_snapshot(source_id="m1", actor="ola", timezone="Europe/Oslo", scope=scope,
                                 windows=list(windows), authority=authority or (AUTH if complete else None),
                                 captured_at=NOW, revision="r7")


def verdict(src, start=START, end=END):
    return availability_verdict(src, SCOPE, "rink-a", start, end, NOW)


def test_manual_is_offline_and_port_conformant():
    src = manual_source(manual())
    assert isinstance(src, IceTimeSourcePort)
    assert not src.capabilities().requires_network
    assert verdict(src) is Verdict.AVAILABLE


def test_empty_manual_does_not_assert_free_ice_and_complete_none_is_distinct():
    unknown = manual_source(manual(windows=(), complete=False))
    assert unknown.coverage(SCOPE)[0].completeness is Completeness.UNKNOWN
    assert verdict(unknown) is Verdict.UNKNOWN
    declared = manual_source(manual(windows=(), complete=True))
    assert declared.coverage(SCOPE)[0].completeness is Completeness.COMPLETE
    assert verdict(declared) is Verdict.UNAVAILABLE  # explicit, authorized "no availability"
    partial = manual_source(manual(complete=False))
    assert partial.coverage(SCOPE)[0].completeness is Completeness.PARTIAL


@pytest.mark.parametrize("windows,needle", [
    (((START, END, AVAIL), (START + timedelta(hours=1), END + timedelta(hours=1), AVAIL)), "overlapping"),
    (((START, END, AVAIL), (START, END, AVAIL)), "duplicate"),
    (((START, END + timedelta(seconds=30), AVAIL),), "sub-minute"),
    (((datetime(2027, 1, 1, tzinfo=OSLO), datetime(2027, 1, 1, 2, tzinfo=OSLO), AVAIL),), "outside"),
])
def test_bad_manual_snapshots_rejected(windows, needle):
    with pytest.raises(IceTimeValidationError, match=needle):
        manual(windows)


def test_wrong_rink_rejected(tmp_path):
    scope = SourceScope("rink-b", SCOPE.from_date, SCOPE.to_date)
    snap = manual(scope=scope, authority=file_auth(document="", venue_id="rink-b"))
    assert snap.scope.venue_id == "rink-b"  # windows adopt the scope venue
    csv = tmp_path / "a.csv"
    csv.write_text("venue_id,date,start,end,kind\nrink-a,2026-11-07,09:00,12:00,available\n")
    with pytest.raises(IceTimeValidationError, match="wrong rink"):
        import_snapshot(csv, source_id="f", timezone="Europe/Oslo", scope=scope, captured_at=NOW)


def test_manual_store_roundtrip_cas_and_diff(tmp_path):
    store = ManualSnapshotStore(tmp_path)
    first = manual()
    assert store.replace(first, None).changes[0].kind is ChangeKind.ADDED
    assert store.load("m1").revision == first.revision
    with pytest.raises(PortError) as err:
        store.replace(manual(windows=()), None)
    assert err.value.code is PortErrorCode.REVISION_CONFLICT
    shorter = manual(windows=((START, END - timedelta(hours=1), AVAIL),))
    diff = store.replace(shorter, first.revision)
    assert [c.kind for c in diff.changes] == [ChangeKind.REDUCED]
    assert diff.invalidates_previews
    revoked = manual(windows=())
    assert store.replace(revoked, shorter.revision).changes[0].kind is ChangeKind.REMOVED
    with pytest.raises(PortError):
        store.load("../x")


def test_manual_store_replace_contention_through_store(tmp_path, monkeypatch):
    """Contention exercised through ManualSnapshotStore.replace(): a held lease
    makes a concurrent replace fail fast with the public error and leaves the
    snapshot unchanged. The 30s production timeout is intentional; the test
    forces a short timeout through the acquire_fd seam so it never blocks."""
    import tournament_scheduler.infrastructure.ice_time.manual as manual_mod
    from tournament_scheduler.infrastructure.local_store_locking import acquire_fd, release_fd

    store = ManualSnapshotStore(tmp_path)
    first = manual()
    store.replace(first, None)

    # Hold the store's own lease file externally.
    lock_path = tmp_path / ".m1.lock"
    held = acquire_fd(lock_path, timeout=0)
    assert held is not None

    # Force replace()'s internal acquire to poll (timeout=0) instead of blocking
    # for the full 30s production timeout.
    monkeypatch.setattr(manual_mod, "acquire_fd", lambda path, timeout: acquire_fd(path, timeout=0))
    try:
        with pytest.raises(PortError) as err:
            store.replace(manual(windows=((START, END + timedelta(hours=1), AVAIL),)), first.revision)
        assert err.value.code is PortErrorCode.UNAVAILABLE
        # Snapshot unchanged by the refused replace.
        assert store.load("m1").revision == first.revision
    finally:
        monkeypatch.undo()
        release_fd(held)

    # Lease released: a correct revision commits immediately.
    later = manual(windows=((START, END + timedelta(hours=1), AVAIL),))
    store.replace(later, first.revision)
    assert store.load("m1").revision == later.revision


def test_acquire_fd_rejects_symlink_lock(tmp_path):
    """Forced-fallback regression: a symlink lock entry must be rejected
    (PortErrorCode.UNAVAILABLE) even where open would otherwise follow it,
    so the lease can never resolve outside the trusted private directory."""
    from tournament_scheduler.application.ports.common import PortError, PortErrorCode
    from tournament_scheduler.infrastructure.local_store_locking import acquire_fd

    lock_path = tmp_path / ".m1.lock"
    target = tmp_path / "target.txt"
    target.write_text("x")
    lock_path.symlink_to(target)

    with pytest.raises(PortError) as err:
        acquire_fd(lock_path, timeout=0)
    assert err.value.code is PortErrorCode.UNAVAILABLE
    assert "symlink" in str(err.value).lower()


def test_acquire_fd_forced_fallback_without_onoFOLLOW(tmp_path, monkeypatch):
    """Forced-fallback regression: simulate a platform without O_NOFOLLOW so the
    pre-open is_symlink guard and the post-open descriptor-identity validation
    are exercised (native Linux has O_NOFOLLOW and would short-circuit via ELOOP).

    Covers: symlink rejection even though open() would follow it; substituted
    entry (descriptor-identity mismatch) rejection; descriptor closed on a failed
    acquisition; an ordinary regular lock remains usable."""
    import os

    from tournament_scheduler.application.ports.common import PortError, PortErrorCode
    from tournament_scheduler.infrastructure.local_store_locking import (
        acquire_fd,
        release_fd,
    )

    # Simulate a platform without O_NOFOLLOW: open() follows symlinks, so the
    # pre-open is_symlink guard and post-open descriptor check must carry the load.
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)

    lock_path = tmp_path / ".m1.lock"
    target = tmp_path / "target.txt"
    target.write_text("x")

    # 1. symlink entry rejected (pre-open is_symlink guard, no O_NOFOLLOW).
    lock_path.symlink_to(target)
    try:
        with pytest.raises(PortError) as err:
            acquire_fd(lock_path, timeout=0)
        assert err.value.code is PortErrorCode.UNAVAILABLE
        assert "symlink" in str(err.value).lower()
    finally:
        lock_path.unlink(missing_ok=True)

    # 2. ordinary regular lock remains usable: acquire, release, re-acquire.
    fd = acquire_fd(lock_path, timeout=0)
    assert fd is not None
    release_fd(fd)
    fd2 = acquire_fd(lock_path, timeout=0)
    assert fd2 is not None
    release_fd(fd2)

    # 3. failed acquisition closes the descriptor (no leaked lock): a held lock
    #    makes a concurrent acquire return None, and the lock is free again after
    #    the holder releases.
    held = acquire_fd(lock_path, timeout=0)
    assert held is not None
    retried = acquire_fd(lock_path, timeout=0)
    assert retried is None
    release_fd(held)
    fresh = acquire_fd(lock_path, timeout=0)
    assert fresh is not None
    release_fd(fresh)

    # 4. substituted entry: open a regular file, then make os.stat report a
    #    different inode for the path -> descriptor-identity mismatch rejection.
    real_stat = os.stat

    def fake_stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        if str(path).endswith(".m1.lock"):
            entries = list(st)
            entries[1] = entries[1] + 1  # different st_ino
            return os.stat_result(tuple(entries))
        return st

    monkeypatch.setattr(os, "stat", fake_stat)
    try:
        with pytest.raises(PortError) as err:
            acquire_fd(lock_path, timeout=0)
        assert err.value.code is PortErrorCode.UNAVAILABLE
        assert "identity" in str(err.value).lower()
    finally:
        monkeypatch.undo()


def test_manual_store_replace_stale_revision_releases_lock(tmp_path):
    store = ManualSnapshotStore(tmp_path)
    first = manual()
    store.replace(first, None)
    # A stale-revision replace is rejected but must not leave the lease held.
    with pytest.raises(PortError) as err:
        store.replace(manual(windows=((START, END + timedelta(hours=1), AVAIL),)), "stale")
    assert err.value.code is PortErrorCode.REVISION_CONFLICT
    # The lock was released: a correct revision commits immediately.
    later = manual(windows=((START, END + timedelta(hours=1), AVAIL),))
    store.replace(later, first.revision)
    assert store.load("m1").revision == later.revision


def test_manual_store_replace_exception_releases_lock(tmp_path, monkeypatch):
    store = ManualSnapshotStore(tmp_path)
    first = manual()
    store.replace(first, None)

    def failing_replace(*_a, **_k):
        raise RuntimeError("simulated writer failure mid-replace")

    monkeypatch.setattr(store, "_replace_locked", failing_replace)
    with pytest.raises(RuntimeError, match="simulated writer failure mid-replace"):
        store.replace(manual(windows=((START, END + timedelta(hours=1), AVAIL),)), first.revision)
    monkeypatch.undo()
    # Lock released despite the failed replace: the next replace succeeds.
    store.replace(manual(windows=((START, END + timedelta(hours=1), AVAIL),)), first.revision)


def test_additions_alone_do_not_invalidate():
    d = diff_snapshots((), manual().windows, Completeness.COMPLETE, Completeness.COMPLETE)
    assert not d.invalidates_previews and not d.is_empty


def file_auth(document="ice.csv", **kw):
    args = dict(issuer="rink office", scope="rink-a November", effective_from=NOW - timedelta(days=1),
                effective_until=NOW + timedelta(days=30), venue_id="rink-a",
                covers_from=SCOPE.from_date, covers_to=SCOPE.to_date, document=document)
    return Authority(**{**args, **kw})


def csv_file(tmp_path, body):
    p = tmp_path / "ice.csv"
    p.write_text("venue_id,date,start,end,kind\n" + body)
    return p


def test_csv_matches_manual_verdict(tmp_path):
    p = csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,available\n")
    snap = import_snapshot(p, source_id="f", timezone="Europe/Oslo", scope=SCOPE,
                           captured_at=NOW, authority=file_auth())
    assert snap.source.fingerprint and snap.source.document == "ice.csv"
    assert [w.starts_at for w in snap.windows] == [START]
    assert verdict(file_source(snap)) is verdict(manual_source(manual())) is Verdict.AVAILABLE
    assert {(w.starts_at, w.ends_at) for w in snap.windows} == {(w.starts_at, w.ends_at) for w in manual().windows}


def test_csv_bad_rows_fail_whole_import(tmp_path):
    p = csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,available\nrink-a,2026-11-08,xx,12:00,available\n")
    with pytest.raises(IceTimeValidationError, match="row 3"):
        import_snapshot(p, source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)


@pytest.mark.parametrize("day,clock", [("2026-03-29", "02:30"), ("2026-10-25", "02:30")])
def test_dst_gap_and_fold_rejected(tmp_path, day, clock):
    p = csv_file(tmp_path, f"rink-a,{day},{clock},04:00,available\n")
    scope = SourceScope("rink-a", datetime(2026, 3, 1, tzinfo=OSLO), datetime(2026, 11, 30, tzinfo=OSLO))
    with pytest.raises(IceTimeValidationError, match="ambiguous or nonexistent"):
        import_snapshot(p, source_id="f", timezone="Europe/Oslo", scope=scope, captured_at=NOW)


def test_xlsx_import(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["venue_id", "date", "start", "end", "kind"])
    ws.append(["rink-a", "2026-11-07", "09:00", "12:00", "available"])
    p = tmp_path / "ice.xlsx"
    wb.save(p)
    snap = import_snapshot(p, source_id="x", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)
    assert [w.ends_at for w in snap.windows] == [END]
    with pytest.raises(PortError):
        import_snapshot(tmp_path / "a.ics", source_id="x", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)


def live(fail=None, events=(), completeness=Completeness.COMPLETE, clock=None):
    state = {"fail": fail}

    def fetch(scope):
        if state["fail"]:
            raise PortError(PortErrorCode.UNAVAILABLE, "down")
        return LivePayload("sha", events, completeness)

    src = LiveCalendarSource("rvv", "Europe/Oslo", fetch, clock or (lambda: NOW))
    return src, state


def test_live_events_block_and_never_assert_booking():
    src, _ = live(events=(("e1", "rink-a", START, END, "Cup"),))
    src.refresh(SCOPE)
    assert src.capabilities().requires_network
    assert verdict(src) is Verdict.UNAVAILABLE
    assert src.observed_events(SCOPE)[0].title == "Cup"


def test_live_failure_retains_stale_limited_evidence():
    src, state = live()
    with pytest.raises(PortError):
        src.coverage(SCOPE)
    src.refresh(SCOPE)
    assert src.coverage(SCOPE)[0].is_fresh(NOW)
    state["fail"] = True
    src.refresh(SCOPE)
    cov = src.coverage(SCOPE)[0]
    assert cov.completeness is Completeness.PARTIAL and not cov.is_fresh(NOW + timedelta(seconds=1))
    assert source_health(src.coverage(SCOPE), NOW + timedelta(hours=1)).status is HealthStatus.PARTIAL


def test_live_failure_beyond_policy_is_error():
    times = iter([NOW, NOW + timedelta(days=5)])
    src, state = live(clock=lambda: next(times))
    src.refresh(SCOPE)
    state["fail"] = True
    with pytest.raises(PortError):
        src.refresh(SCOPE)


def test_health_manual_vs_unconfigured():
    assert source_health((), NOW).status is HealthStatus.UNCONFIGURED
    cov = manual_source(manual()).coverage(SCOPE)
    assert source_health(cov, NOW).status is HealthStatus.CURRENT
    assert source_health(cov, NOW + timedelta(days=60)).status is HealthStatus.AUTHORITY_EXPIRED
    unk = manual_source(manual(windows=(), complete=False)).coverage(SCOPE)
    assert source_health(unk, NOW).status is HealthStatus.UNVERIFIED


def test_independent_contradictory_sources_require_review(tmp_path):
    a = manual().windows
    b = import_snapshot(csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,blocked\n"),
                        source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW).windows
    conflicts = find_conflicts(a + b)
    assert [c.kind for c in conflicts] == [ConflictKind.CONTRADICTORY_SOURCES]
    assert find_conflicts(a + a) == ()


def test_blocked_window_overrides_available_for_revoked_allocation():
    src = manual_source(manual(((START, END, AVAIL), (START, START + timedelta(hours=1), WindowKind.BLOCKED))))
    assert verdict(src, START, START + timedelta(hours=1)) is Verdict.UNAVAILABLE
    assert verdict(src, START + timedelta(hours=1), END) is Verdict.AVAILABLE


# ---- review round 1 regressions ----

def test_available_requires_trusted_fresh_complete_evidence(tmp_path):
    assert verdict(manual_source(manual(complete=False))) is Verdict.UNKNOWN  # unverified manual
    partial = import_snapshot(csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,available\n"),
                              source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)
    assert partial.completeness is Completeness.PARTIAL
    assert verdict(file_source(partial)) is Verdict.UNKNOWN
    late = availability_verdict(manual_source(manual()), SCOPE, "rink-a", START, END,
                                NOW + timedelta(days=31))
    assert late is Verdict.UNKNOWN  # authority expired
    outside = SourceScope("rink-a", SCOPE.from_date, SCOPE.to_date + timedelta(days=30))
    assert availability_verdict(manual_source(manual()), outside, "rink-a", START, END, NOW) is Verdict.UNKNOWN


def test_stale_live_retention_is_never_available():
    wins = (AllocationWindowFor(START, END),)
    src, state = live_with(allocations=wins)
    src.refresh(SCOPE)
    assert verdict(src) is Verdict.AVAILABLE
    state["fail"] = True
    src.refresh(SCOPE)
    assert verdict(src) is Verdict.UNKNOWN


def AllocationWindowFor(start, end):
    from tournament_scheduler.application.ports.common import SourceKind, SourceRef
    from tournament_scheduler.application.ports.ice_time import AllocationWindow

    ref = SourceRef("tmp", SourceKind.LIVE, NOW, "Europe/Oslo", fingerprint="x")
    return AllocationWindow(ref, "rink-a", start, end, AVAIL)


def live_with(allocations=(), events=(), completeness=Completeness.COMPLETE):
    state = {"fail": False}

    def fetch(scope):
        if state["fail"]:
            raise PortError(PortErrorCode.UNAVAILABLE, "down")
        return LivePayload("sha", events, completeness, allocations)

    return LiveCalendarSource("rvv", "Europe/Oslo", fetch, lambda: NOW), state


def test_revision_and_diff_cover_observed_events():
    def snap(events):
        from tournament_scheduler.application.ports.common import SourceKind, SourceRef
        from tournament_scheduler.application.ports.ice_time import ObservedCalendarEvent
        from tournament_scheduler.infrastructure.ice_time.snapshot import IceTimeSnapshot

        ref = SourceRef("rvv", SourceKind.LIVE, NOW, "Europe/Oslo", fingerprint="x")
        evs = tuple(ObservedCalendarEvent(ref, i, "rink-a", s, e, t) for i, s, e, t in events)
        return IceTimeSnapshot(ref, SCOPE, Completeness.PARTIAL, (), evs)

    a = snap([("e1", START, END, "Cup")])
    assert a.revision != snap([]).revision
    assert a.revision != snap([("e1", START, END - timedelta(hours=1), "Cup")]).revision
    assert a.revision == snap([("e1", START, END, "Cup")]).revision
    d = diff_snapshots((), (), Completeness.PARTIAL, Completeness.PARTIAL, a.events, ())
    assert [c.kind for c in d.event_changes] == [ChangeKind.REMOVED] and d.invalidates_previews
    moved = snap([("e1", START, END - timedelta(hours=1), "Cup")])
    d = diff_snapshots((), (), Completeness.PARTIAL, Completeness.PARTIAL, a.events, moved.events)
    assert [c.kind for c in d.event_changes] == [ChangeKind.REDUCED]
    d = diff_snapshots((), (), Completeness.PARTIAL, Completeness.PARTIAL, (), a.events)
    assert [c.kind for c in d.event_changes] == [ChangeKind.ADDED] and not d.is_empty


def test_live_cache_is_per_scope():
    src, _ = live(events=(("e1", "rink-a", START, END, "Cup"),))
    src.refresh(SCOPE)
    other_venue = SourceScope("rink-b", SCOPE.from_date, SCOPE.to_date)
    other_range = SourceScope("rink-a", SCOPE.from_date, SCOPE.to_date + timedelta(days=5))
    for unrefreshed in (other_venue, other_range):
        with pytest.raises(PortError) as err:
            src.observed_events(unrefreshed)
        assert err.value.code is PortErrorCode.UNAVAILABLE
    src.refresh(other_range)
    assert src.observed_events(SCOPE) and src.observed_events(other_range)


def test_malformed_live_payload_rejected_atomically():
    good = {"p": LivePayload("sha", (("e1", "rink-a", START, END, "Cup"),), Completeness.COMPLETE)}
    src = LiveCalendarSource("rvv", "Europe/Oslo", lambda scope: good["p"], lambda: NOW)
    src.refresh(SCOPE)
    for bad in (
        (("e2", "rink-b", START, END, "x"),),                                     # wrong rink
        (("e3", "rink-a", START, END + timedelta(seconds=5), "x"),),              # precision
        (("e4", "rink-a", END, START, "x"),),                                     # inverted
        (("e5", "rink-a", datetime(2027, 1, 1, tzinfo=OSLO), datetime(2027, 1, 1, 2, tzinfo=OSLO), "x"),),
        (("e6", "rink-a", START, END, "x"), ("e6", "rink-a", START, END, "y")),   # duplicate id
        (("e7", "rink-a", datetime(2026, 11, 7, 9), END, "x"),),                  # naive
    ):
        good["p"] = LivePayload("sha2", bad, Completeness.COMPLETE)
        with pytest.raises(IceTimeValidationError):
            src.refresh(SCOPE)
        assert [e.event_id for e in src.observed_events(SCOPE)] == ["e1"]  # previous snapshot intact


def test_authority_is_typed_validated_and_roundtrips(tmp_path):
    with pytest.raises(ValueError):
        Authority("", "scope", NOW, NOW + timedelta(days=1), *COVER)
    with pytest.raises(ValueError):
        Authority("ola", "scope", NOW, NOW, *COVER)
    with pytest.raises(ValueError):
        manual(authority=Authority("ola", "s", NOW + timedelta(days=1), NOW + timedelta(days=2), *COVER))
    store = ManualSnapshotStore(tmp_path)
    snap = manual()
    store.replace(snap, None)
    back = store.load("m1")
    assert back.authority == AUTH and back.source.revision == "r7"
    assert back.fresh_until == AUTH.effective_until and back.revision == snap.revision
    other = manual(authority=Authority("kari", "rink-a November", AUTH.effective_from, AUTH.effective_until, *COVER))
    assert other.revision != snap.revision  # a new issuer changes revision identity


def test_header_validated_without_rows(tmp_path):
    p = tmp_path / "e.csv"
    p.write_text("venue,day\n")
    with pytest.raises(IceTimeValidationError, match="missing columns"):
        import_snapshot(p, source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)
    ok = csv_file(tmp_path, "")
    assert import_snapshot(ok, source_id="f", timezone="Europe/Oslo", scope=SCOPE,
                           captured_at=NOW).completeness is Completeness.UNKNOWN
    declared = import_snapshot(ok, source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW,
                               authority=file_auth())
    assert declared.completeness is Completeness.COMPLETE and not declared.windows


def test_concurrent_writers_are_serialized(tmp_path):
    import threading

    store = ManualSnapshotStore(tmp_path)
    first = manual()
    store.replace(first, None)
    results, barrier = [], threading.Barrier(4)

    def writer(i):
        snap = manual(windows=((START, END - timedelta(minutes=30 * (i + 1)), AVAIL),))
        barrier.wait()
        try:
            store.replace(snap, first.revision)
            results.append("ok")
        except PortError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1
    assert results.count(PortErrorCode.REVISION_CONFLICT) == 3


def test_legacy_fixed_allocation_parity_through_port():
    from tournament_scheduler.infrastructure.ice_time.legacy_calendar import legacy_events_fetcher
    from tournament_scheduler.pipeline.fixed_allocation_source import run_fixed_allocation_source

    start, end = datetime(2026, 11, 1), datetime(2026, 12, 1)
    legacy = run_fixed_allocation_source("Sandefjord Penguins", start, end)
    scope = SourceScope("sandefjord-rink", start.replace(tzinfo=OSLO), end.replace(tzinfo=OSLO))
    src = LiveCalendarSource("sandefjord-fixed", "Europe/Oslo", legacy_events_fetcher(
        lambda a, b: run_fixed_allocation_source("Sandefjord Penguins", a, b),
        venue_id="sandefjord-rink", timezone="Europe/Oslo", completeness=Completeness.COMPLETE),
        lambda: NOW)
    legacy = [e for e in legacy if e.end_datetime.replace(tzinfo=OSLO) > scope.from_date
              and e.datetime.replace(tzinfo=OSLO) < scope.to_date]
    assert legacy
    src.refresh(scope)
    seen = sorted((e.starts_at, e.ends_at) for e in src.observed_events(scope))
    assert seen == sorted((e.datetime.replace(tzinfo=OSLO), e.end_datetime.replace(tzinfo=OSLO)) for e in legacy)
    first = legacy[0]
    assert availability_verdict(src, scope, "sandefjord-rink", first.datetime.replace(tzinfo=OSLO),
                                first.end_datetime.replace(tzinfo=OSLO), NOW) is Verdict.UNAVAILABLE


def test_composition_uses_shared_conflict_policy_for_contradictory_sources(tmp_path):
    from tests.test_season_input_adapters import _bundle
    from tournament_scheduler.application.input_composition import (
        EvidenceNotReady, Readiness, compose_planning_evidence,
    )
    from tournament_scheduler.input_adapters import LocalBundleAdapter

    season = LocalBundleAdapter(_bundle(tmp_path / "b"), clock=lambda: NOW).read()
    allowed = manual_source(manual())
    blocked = file_source(import_snapshot(
        csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,blocked\n"), source_id="f",
        timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW, authority=file_auth()))
    ev = compose_planning_evidence(season, [allowed, blocked], [SCOPE], now=NOW)
    assert ConflictKind.CONTRADICTORY_SOURCES in {c.kind for c in ev.conflicts}
    assert ev.readiness is Readiness.INCOMPLETE
    with pytest.raises(EvidenceNotReady):
        ev.trusted_capacity()
    agreeing = compose_planning_evidence(season, [allowed], [SCOPE], now=NOW)
    assert agreeing.readiness is Readiness.READY and not agreeing.conflicts


# ---- review round 2 regressions ----

def test_complete_file_import_requires_valid_typed_authority(tmp_path):
    p = csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,available\n")
    kw = dict(source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)
    without = import_snapshot(p, **kw)
    assert without.completeness is Completeness.PARTIAL and without.authority is None
    with pytest.raises(IceTimeValidationError, match="does not match imported file"):
        import_snapshot(p, authority=file_auth(document="other.csv"), **kw)
    with pytest.raises(IceTimeValidationError, match="effective interval"):
        import_snapshot(p, authority=file_auth(effective_from=NOW + timedelta(days=1),
                                               effective_until=NOW + timedelta(days=2)), **kw)
    from tournament_scheduler.application.ports.ice_time import Completeness as C
    from tournament_scheduler.infrastructure.ice_time.snapshot import IceTimeSnapshot
    with pytest.raises(IceTimeValidationError, match="typed authority"):
        IceTimeSnapshot(without.source, SCOPE, C.COMPLETE, without.windows, fresh_until=NOW + timedelta(days=1))
    ok = import_snapshot(p, authority=file_auth(), **kw)
    assert ok.authority.document == "ice.csv" and ok.fresh_until == ok.authority.effective_until
    assert ok.revision != without.revision
    assert ok.revision != import_snapshot(p, authority=file_auth(issuer="someone else"), **kw).revision


def test_manual_health_distinguishes_expired_authority_from_age():
    short = Authority("ola", "rink-a", NOW - timedelta(days=1), NOW + timedelta(days=5), *COVER)
    cov = manual_source(manual(authority=short)).coverage(SCOPE)
    assert source_health(cov, NOW + timedelta(days=1)).status is HealthStatus.CURRENT
    assert source_health(cov, NOW + timedelta(days=6)).status is HealthStatus.AUTHORITY_EXPIRED
    long_ = manual_source(manual()).coverage(SCOPE)  # valid 30 days, aged 31 > reattest_after
    assert source_health(long_, NOW + timedelta(days=10), timedelta(days=7)).status \
        is HealthStatus.NEEDS_REATTESTATION


def test_authority_change_with_identical_windows_invalidates_previews(tmp_path):
    store = ManualSnapshotStore(tmp_path)
    first = manual()
    store.replace(first, None)
    shorter = manual(authority=Authority("ola", "rink-a November", AUTH.effective_from,
                                         NOW + timedelta(days=2), *COVER))
    assert shorter.windows == first.windows and shorter.revision != first.revision
    diff = store.replace(shorter, first.revision)
    assert diff.authority_changed and not diff.changes and diff.invalidates_previews and not diff.is_empty
    same = store.replace(shorter, shorter.revision)
    assert same.is_empty and not same.invalidates_previews


# ---- review round 3: authority bound to structured scope ----

def test_authority_must_cover_declared_venue_and_period(tmp_path):
    p = csv_file(tmp_path, "rink-a,2026-11-07,09:00,12:00,available\n")
    kw = dict(source_id="f", timezone="Europe/Oslo", scope=SCOPE, captured_at=NOW)
    wrong_rink = {"venue_id": "rink-b"}
    short_period = {"covers_to": SCOPE.to_date - timedelta(days=10)}
    late_period = {"covers_from": SCOPE.from_date + timedelta(days=1)}
    for bad in (wrong_rink, short_period, late_period):
        with pytest.raises(IceTimeValidationError, match="does not cover"):
            import_snapshot(p, authority=file_auth(**bad), **kw)
        a = file_auth(document="", **bad)
        with pytest.raises(IceTimeValidationError, match="does not cover"):
            manual(authority=a)
    wider = dict(covers_from=SCOPE.from_date - timedelta(days=30), covers_to=SCOPE.to_date + timedelta(days=30))
    assert import_snapshot(p, authority=file_auth(**wider), **kw).completeness is Completeness.COMPLETE
    assert manual(authority=file_auth(document="", **wider)).completeness is Completeness.COMPLETE
    assert import_snapshot(p, authority=file_auth(), **kw).completeness is Completeness.COMPLETE
    with pytest.raises(ValueError):
        file_auth(venue_id=" ")
    with pytest.raises(ValueError):
        file_auth(covers_to=SCOPE.from_date)


def test_authority_coverage_is_in_revision_and_roundtrips(tmp_path):
    wider = file_auth(document="", covers_to=SCOPE.to_date + timedelta(days=30))
    assert manual(authority=wider).revision != manual().revision
    store = ManualSnapshotStore(tmp_path)
    snap = manual(authority=wider)
    store.replace(snap, None)
    back = store.load("m1")
    assert back.authority == wider and back.revision == snap.revision
