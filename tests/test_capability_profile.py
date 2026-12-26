"""Tests for the shared read-only operate capability profile (issue966 bounded slice).

Covers:
- Readiness-first enforcement: capability execution requires verified readiness
- Deny-by-default profile: only explicitly listed capabilities are available
- Mapping parity: same profile and authoritative facts across adapters (Claude Code, Pi)
- Actionable unsupported/missing authority reporting
- Read-only intent cannot reach canonical mutation, booking approval, evidence commits, or publication
"""

from __future__ import annotations

import pytest
from dataclasses import replace

from tournament_scheduler.local_api.capability_profile import (
    READ_ONLY_PROFILE,
    ProfileKind,
)
from tournament_scheduler.local_api.capability_executor import (
    UnsupportedReason,
    ReadinessFirstExecutor,
    create_readiness_first_executor,
    unsupported_to_error,
)
from tournament_scheduler.local_api.adapter_mappings import (
    CLAUDE_CODE_MAPPING,
    PI_MAPPING,
    get_adapter_mapping,
)
from tournament_scheduler.application.ports.readiness import ReadinessReason as R, ReadinessReport, ReadinessStatus
from tournament_scheduler.local_api.tools import Capability

from tests.local_api_support import SEASON, make_app, make_workspace


class TestCapabilityProfileStructure:
    """Tests for the profile structure and descriptors."""

    def test_profile_is_read_only_kind(self):
        assert READ_ONLY_PROFILE.kind is ProfileKind.READ_ONLY

    def test_profile_lists_every_capability(self):
        names = READ_ONLY_PROFILE.names()
        assert names == (
            Capability.SEASON_SUMMARY.value,
            Capability.TOURNAMENT_INSPECTION.value,
            Capability.ICE_TIME_SOURCES.value,
            Capability.MOVE_PREVIEW.value,
            Capability.CONSTRAINTS.value,
            Capability.BOOKING_STATUS.value,
            Capability.MOVE_CANDIDATES.value,
            Capability.REPLACEMENT_CANDIDATES.value,
            Capability.SHORTAGE_CANDIDATES.value,
            Capability.CHANGE_PREVIEW.value,
            Capability.REQUEST_PREVIEW.value,
            Capability.CHANGE_HISTORY.value,
        )
        assert set(names) == {c.value for c in Capability}

    def test_all_capabilities_are_read_only_kinds(self):
        for cap in READ_ONLY_PROFILE.capabilities:
            assert cap.kind in ("inspect", "search", "preview")

    def test_move_preview_requires_writable_and_readiness(self):
        cap = READ_ONLY_PROFILE.get(Capability.MOVE_PREVIEW.value)
        assert cap is not None
        assert cap.requires_writable is True
        assert cap.requires_readiness is True
        assert cap.requires_provider is False

    def test_other_capabilities_do_not_require_writable(self):
        for name in (Capability.SEASON_SUMMARY.value, Capability.TOURNAMENT_INSPECTION.value, Capability.ICE_TIME_SOURCES.value):
            cap = READ_ONLY_PROFILE.get(name)
            assert cap is not None
            assert cap.requires_writable is False
            assert cap.requires_readiness is True
            assert cap.requires_provider is False


class TestDenyByDefault:
    """Deny-by-default: only explicitly listed capabilities are available."""

    def test_unknown_capability_returns_not_in_profile(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        # Unknown capability should be denied
        result = runner.execute("unknown_capability", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.NOT_IN_PROFILE
        assert result.detail is not None and "not in the read-only profile" in result.detail

    def test_known_capabilities_are_allowed(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        for name in READ_ONLY_PROFILE.names():
            cap = READ_ONLY_PROFILE.get(name)
            args: dict[str, str] = {}
            if name != Capability.ICE_TIME_SOURCES.value:
                args["season"] = SEASON
            if name == Capability.TOURNAMENT_INSPECTION.value:
                args["tournament_id"] = "u10-a-20260912"
            result = runner.execute(name, args)  # noqa: S608 (not SQL)
            # Should not be denied for "not in profile"
            assert result.error is not UnsupportedReason.NOT_IN_PROFILE, f"{name}: {result.detail}"


class TestReadinessFirstEnforcement:
    """Readiness-first: capability execution requires verified readiness."""

    def test_readiness_checked_before_execution(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        # Valid readiness should allow execution
        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is True
        assert result.readiness is not None
        assert result.readiness.status is ReadinessStatus.READY

    def test_failed_readiness_blocks_execution(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)

        # Create a readiness check that fails
        class FailingReadiness:
            def check(self) -> ReadinessReport:
                return ReadinessReport(
                    backend="test",
                    status=ReadinessStatus.REVIEW_REQUIRED,
                    reason_code=R.STORE_UNAVAILABLE,
                    detail="test failure",
                )

        runner = ReadinessFirstExecutor(
            profile=READ_ONLY_PROFILE,
            tool_registry=app.operate.tools,
            readiness_check=FailingReadiness(),
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.READINESS_NOT_VERIFIED
        assert result.detail is not None and "store_unavailable" in result.detail.lower()
        assert result.readiness is not None
        assert result.readiness.status is ReadinessStatus.REVIEW_REQUIRED

    def test_forged_ready_report_cannot_bypass_configured_checker(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)

        class FailingReadiness:
            def check(self) -> ReadinessReport:
                return ReadinessReport(
                    backend="test",
                    status=ReadinessStatus.REVIEW_REQUIRED,
                    reason_code=R.STORE_UNAVAILABLE,
                    detail="test failure",
                )

        invoked: list[str] = []
        real_invoke = app.operate.tools.invoke

        def spy(name, **kwargs):
            invoked.append(name)
            return real_invoke(name, **kwargs)

        app.operate.tools.invoke = spy  # type: ignore[method-assign]
        runner = ReadinessFirstExecutor(
            profile=READ_ONLY_PROFILE,
            tool_registry=app.operate.tools,
            readiness_check=FailingReadiness(),
            season=SEASON,
            operator="op",
            provider_configured=True,
        )
        forged = ReadinessReport(backend="forged", status=ReadinessStatus.READY, reason_code=R.READY_CURRENT, detail="forged",
                                workflow_version="forged")

        # A caller-supplied READY report is not an accepted parameter at all.
        with pytest.raises(TypeError):
            runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON}, readiness=forged)  # type: ignore[call-arg]
        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})
        assert result.success is False
        assert result.error is UnsupportedReason.READINESS_NOT_VERIFIED
        assert invoked == []

    def test_readiness_precedes_owner_invocation(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        events: list[str] = []

        class Recording:
            def check(self) -> ReadinessReport:
                events.append("readiness")
                return app.operate.readiness.check()

        real_invoke = app.operate.tools.invoke

        def spy(name, **kwargs):
            events.append(f"invoke:{name}")
            return real_invoke(name, **kwargs)

        app.operate.tools.invoke = spy  # type: ignore[method-assign]
        runner = ReadinessFirstExecutor(
            profile=READ_ONLY_PROFILE,
            tool_registry=app.operate.tools,
            readiness_check=Recording(),
            season=SEASON,
            operator="op",
            provider_configured=True,
        )
        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})
        assert result.success is True
        assert events == ["readiness", "invoke:season_summary"]


class TestProviderRequirement:
    """Provider configuration requirement for capabilities that need it."""

    def test_move_preview_does_not_require_provider_for_structured_gesture(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=False,  # No provider
        )

        # MOVE_PREVIEW with structured gesture should work without provider
        result = runner.execute(
            Capability.MOVE_PREVIEW.value,
            {
                "season": SEASON,
                "tournament_id": "u10-a-20260912",
                "dimension": "date",
                "value": "2026-09-13",
                "expected_revision": app.operate.uses.revision(SEASON),
                "timezone": "Europe/Oslo",
            },
        )  # noqa: S608 (not SQL)
        # Should not fail due to provider not configured
        assert result.error is not UnsupportedReason.PROVIDER_NOT_CONFIGURED


class TestSeasonSealedReadOnly:
    """Sealed season is read-only: move preview allowed but apply blocked."""

    def test_sealed_season_blocks_writable_capabilities(self, tmp_path, monkeypatch):
        ws = make_workspace(tmp_path)
        app, service = make_app(ws)

        # Mock season as sealed
        monkeypatch.setattr(service, "season_lifecycle_report",
                            lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})

        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        # MOVE_PREVIEW requires writable - should be blocked
        result = runner.execute(
            Capability.MOVE_PREVIEW.value,
            {
                "season": SEASON,
                "tournament_id": "u10-a-20260912",
                "dimension": "date",
                "value": "2026-09-13",
                "expected_revision": app.operate.uses.revision(SEASON),
                "timezone": "Europe/Oslo",
            },
        )  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.SEASON_SEALED

    def test_writable_season_move_preview_is_not_refused(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )
        result = runner.execute(
            Capability.MOVE_PREVIEW.value,
            {
                "season": SEASON,
                "tournament_id": "u10-a-20260912",
                "dimension": "date",
                "value": "2026-09-13",
                "expected_revision": app.operate.uses.revision(SEASON),
                "timezone": "Europe/Oslo",
            },
        )
        assert result.error is not UnsupportedReason.SEASON_SEALED
        assert result.success is True, result.detail

    def test_non_boolean_sealed_fails_closed(self, tmp_path, monkeypatch):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        for bad in ({"sealed": "no"}, {"sealed": None}, {"mode": "writable"}, ["x"]):
            class Stub:
                def invoke(self, name, **kwargs):
                    return bad

            runner = create_readiness_first_executor(
                tool_registry=Stub(),  # type: ignore[arg-type]
                readiness_check=app.operate.readiness,
                season=SEASON,
                operator="op",
                provider_configured=True,
            )
            assert runner._season_writable(SEASON) is False
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )
        assert runner._season_writable(SEASON) is True

    def test_sealed_season_allows_inspect_capabilities(self, tmp_path, monkeypatch):
        ws = make_workspace(tmp_path)
        app, service = make_app(ws)

        monkeypatch.setattr(service, "season_lifecycle_report",
                            lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})

        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        # Inspect capabilities should still work
        for name in (Capability.SEASON_SUMMARY.value, Capability.TOURNAMENT_INSPECTION.value, Capability.ICE_TIME_SOURCES.value):
            args: dict[str, str] = {}
            if name != Capability.ICE_TIME_SOURCES.value:
                args["season"] = SEASON
            if name == Capability.TOURNAMENT_INSPECTION.value:
                args["tournament_id"] = "u10-a-20260912"
            result = runner.execute(name, args)  # noqa: S608 (not SQL)
            assert result.success is True, f"{name}: {result.detail}"


class TestCallerFactsCannotRelaxAuthority:
    """execute() takes no caller-supplied provider/writable/operator facts: the authority decides."""

    @staticmethod
    def _move_args(app):
        return {
            "season": SEASON,
            "tournament_id": "u10-a-20260912",
            "dimension": "date",
            "value": "2026-09-13",
            "expected_revision": app.operate.uses.revision(SEASON),
            "timezone": "Europe/Oslo",
        }

    @staticmethod
    def _spy(app):
        calls: list[str] = []
        real = app.operate.tools.invoke

        def spy(name, **kwargs):
            calls.append(name)
            return real(name, **kwargs)

        app.operate.tools.invoke = spy  # type: ignore[method-assign]
        return calls

    def _runner(self, app, **kw):
        return create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=kw.get("provider_configured", True),
        )

    def test_sealed_season_ignores_caller_writable_true(self, tmp_path, monkeypatch):
        app, service = make_app(make_workspace(tmp_path))
        monkeypatch.setattr(service, "season_lifecycle_report",
                            lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})
        args = self._move_args(app)
        calls = self._spy(app)
        runner = self._runner(app)
        with pytest.raises(TypeError):
            runner.execute(Capability.MOVE_PREVIEW.value, args, season_writable=True)  # type: ignore[call-arg]
        result = runner.execute(Capability.MOVE_PREVIEW.value, args)
        assert result.error is UnsupportedReason.SEASON_SEALED
        assert Capability.MOVE_PREVIEW.value not in calls

    def test_writable_season_ignores_caller_writable_false(self, tmp_path):
        # Chosen rule: caller facts are not accepted at all (parameter removed), so a
        # caller-supplied False is rejected as a TypeError rather than silently narrowing.
        app, _ = make_app(make_workspace(tmp_path))
        args = self._move_args(app)
        runner = self._runner(app)
        with pytest.raises(TypeError):
            runner.execute(Capability.MOVE_PREVIEW.value, args, season_writable=False)  # type: ignore[call-arg]
        result = runner.execute(Capability.MOVE_PREVIEW.value, args)
        assert result.success is True, result.detail

    def test_provider_override_cannot_relax_missing_provider(self, tmp_path):
        app, _ = make_app(make_workspace(tmp_path))
        profile = replace(
            READ_ONLY_PROFILE,
            capabilities=tuple(
                replace(c, requires_provider=True) if c.name == Capability.SEASON_SUMMARY.value else c
                for c in READ_ONLY_PROFILE.capabilities
            ),
        )
        calls = self._spy(app)
        runner = ReadinessFirstExecutor(
            profile=profile,
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=False,
        )
        with pytest.raises(TypeError):
            runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON}, provider_configured=True)  # type: ignore[call-arg]
        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})
        assert result.error is UnsupportedReason.PROVIDER_NOT_CONFIGURED
        assert calls == []

    def test_operator_override_not_accepted(self, tmp_path):
        app, _ = make_app(make_workspace(tmp_path))
        runner = self._runner(app)
        with pytest.raises(TypeError):
            runner.execute(Capability.MOVE_PREVIEW.value, self._move_args(app), operator="other")  # type: ignore[call-arg]


class TestMappingParity:
    """Same profile and authoritative facts across adapters (Claude Code, Pi)."""

    def test_claude_code_mapping_exists(self):
        mapping = get_adapter_mapping("claude_code")
        assert mapping is not None
        assert isinstance(mapping, CLAUDE_CODE_MAPPING.__class__)

    def test_pi_mapping_exists(self):
        mapping = get_adapter_mapping("pi")
        assert mapping is not None
        assert isinstance(mapping, PI_MAPPING.__class__)

    def test_unknown_adapter_returns_none(self):
        assert get_adapter_mapping("unknown") is None

    def test_claude_code_mapping_produces_same_capabilities(self):
        schema = CLAUDE_CODE_MAPPING.to_tool_schema(READ_ONLY_PROFILE)
        assert len(schema) == len(READ_ONLY_PROFILE.capabilities)
        names = {tool["name"] for tool in schema}
        expected = {f"rvv_operate_{cap.name}" for cap in READ_ONLY_PROFILE.capabilities}
        assert names == expected

    def test_pi_mapping_produces_same_capabilities(self):
        schema = PI_MAPPING.to_tool_schema(READ_ONLY_PROFILE)
        assert len(schema) == len(READ_ONLY_PROFILE.capabilities)
        names = {tool["name"] for tool in schema}
        expected = {f"rvv.operate.{cap.name}" for cap in READ_ONLY_PROFILE.capabilities}
        assert names == expected

    def test_both_mappings_have_same_capability_count_and_names(self):
        cc_schema = CLAUDE_CODE_MAPPING.to_tool_schema(READ_ONLY_PROFILE)
        pi_schema = PI_MAPPING.to_tool_schema(READ_ONLY_PROFILE)

        cc_names = sorted(t["name"].replace("rvv_operate_", "") for t in cc_schema)
        pi_names = sorted(t["name"].replace("rvv.operate.", "") for t in pi_schema)

        assert cc_names == pi_names == sorted(READ_ONLY_PROFILE.names())

    def test_both_mappings_preserve_descriptions_and_parameters(self):
        cc_schema = CLAUDE_CODE_MAPPING.to_tool_schema(READ_ONLY_PROFILE)
        pi_schema = PI_MAPPING.to_tool_schema(READ_ONLY_PROFILE)

        cc_by_name = {t["name"]: t for t in cc_schema}
        pi_by_name = {t["name"]: t for t in pi_schema}

        for cap in READ_ONLY_PROFILE.capabilities:
            cc_tool = cc_by_name[f"rvv_operate_{cap.name}"]
            pi_tool = pi_by_name[f"rvv.operate.{cap.name}"]

            assert cc_tool["description"] == cap.description
            assert pi_tool["description"] == cap.description
            assert cc_tool["inputSchema"] == dict(cap.parameters)
            assert pi_tool["parameters"] == dict(cap.parameters)


class TestActionableUnsupportedReporting:
    """Actionable unsupported/missing authority reporting."""

    def test_unsupported_to_error_produces_actionable_payload(self):
        for reason in UnsupportedReason:
            error = unsupported_to_error(reason, "test detail")
            assert error["error"] == "unsupported_capability"
            assert error["reason"] == reason.value
            assert error["detail"] == "test detail"
            assert error["actionable"] == (reason != UnsupportedReason.INTERNAL)

    def test_executor_reports_not_in_profile(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute("nonexistent", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.error is UnsupportedReason.NOT_IN_PROFILE
        assert result.detail is not None

    def test_executor_reports_readiness_failure(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)

        class FailingReadiness:
            def check(self) -> ReadinessReport:
                return ReadinessReport(
                    backend="test",
                    status=ReadinessStatus.REVIEW_REQUIRED,
                    reason_code=R.WRITER_LOCKED,
                    detail="writer locked",
                )

        runner = ReadinessFirstExecutor(
            profile=READ_ONLY_PROFILE,
            tool_registry=app.operate.tools,
            readiness_check=FailingReadiness(),
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute(Capability.SEASON_SUMMARY.value, {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.error is UnsupportedReason.READINESS_NOT_VERIFIED
        assert result.detail is not None and "writer_locked" in result.detail.lower()
        assert result.readiness is not None


class TestReadOnlyIntentCannotReachMutations:
    """Hermetic tests: read-only intent cannot reach canonical mutation, booking approval,
    evidence commits, or publication."""

    def test_profile_contains_no_mutating_capabilities(self):
        # Profile only has inspect, search, preview - no apply, approve, publish, etc.
        # Check capability names (not descriptions which may contain words like "applying" as part of "without applying")
        mutating_keywords = ("apply", "approve", "publish", "commit", "write", "mutate", "delete", "create")
        for cap in READ_ONLY_PROFILE.capabilities:
            for kw in mutating_keywords:
                assert kw not in cap.name.lower(), f"capability name {cap.name} contains {kw}"
            assert cap.kind in ("inspect", "search", "preview")

    def test_executor_cannot_invoke_apply_move(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        # apply_move is not in the profile
        result = runner.execute("apply_move", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.NOT_IN_PROFILE

    def test_executor_cannot_invoke_approve_tournament(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute("approve_tournament", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.NOT_IN_PROFILE

    def test_executor_cannot_invoke_publish_season(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute("publish_season", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.NOT_IN_PROFILE

    def test_executor_cannot_invoke_evidence_commit(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        result = runner.execute("commit_evidence", {"season": SEASON})  # noqa: S608 (not SQL)
        assert result.success is False
        assert result.error is UnsupportedReason.NOT_IN_PROFILE


class TestDiscovery:
    """Capability discovery document."""

    def test_discovery_returns_full_profile(self, tmp_path):
        ws = make_workspace(tmp_path)
        app, _ = make_app(ws)
        runner = create_readiness_first_executor(
            tool_registry=app.operate.tools,
            readiness_check=app.operate.readiness,
            season=SEASON,
            operator="op",
            provider_configured=True,
        )

        discovery = runner.discover()
        assert discovery["profile_kind"] == "read_only"
        assert discovery["profile_version"] == 6
        assert len(discovery["capabilities"]) == len(READ_ONLY_PROFILE.capabilities)

        for cap in discovery["capabilities"]:
            assert "name" in cap
            assert "kind" in cap
            assert "description" in cap
            assert "parameters" in cap
            assert "requires_readiness" in cap
            assert "requires_provider" in cap
            assert "requires_writable" in cap
